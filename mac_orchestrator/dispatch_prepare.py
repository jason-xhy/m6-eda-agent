"""B's bounded intake-to-delivery preparation; no UI actions or task claims."""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from mac_companion.delivery import DeliveryError
from mac_companion.supervisor import SupervisorError, get_task
from mac_orchestrator.chat_dispatch import enqueue_ready_task

STATES = frozenset(("waiting_approval", "queued", "ready", "running",
                    "awaiting_evaluation", "interrupted", "blocked",
                    "completed", "failed", "cancelled"))
_FIELDS = {"task_id", "backend", "manifest_sha256", "source_commit_sha", "supervisor_status"}


def _observations(result: dict) -> list[dict]:
    """Reject malformed or conflicting poll receipts before any queue write."""
    if (not isinstance(result, dict) or result.get("schema_version") != "1"
            or result.get("status") != "ok" or type(result.get("sessions_created")) is not int
            or result["sessions_created"] != 0):
        raise SupervisorError("invalid intake receipt")
    observations = []
    seen = set()
    for group, count in (("accepted", "accepted_count"), ("duplicates", "duplicate_count")):
        items = result.get(group)
        size = result.get(count)
        if not isinstance(items, list) or type(size) is not int or size != len(items):
            raise SupervisorError("invalid intake receipt count")
        if len(observations) + size > 50:
            raise SupervisorError("intake receipt exceeds task limit")
        for item in items:
            if not isinstance(item, dict) or set(item) != _FIELDS:
                raise SupervisorError("invalid intake observation")
            task_id = item["task_id"]
            if (not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,79}", task_id)
                    or task_id in seen or item["backend"] != "chatgpt_ui"
                    or not isinstance(item["supervisor_status"], str)
                    or item["supervisor_status"] not in STATES
                    or not isinstance(item["manifest_sha256"], str)
                    or not re.fullmatch(r"[0-9a-f]{64}", item["manifest_sha256"])
                    or not isinstance(item["source_commit_sha"], str)
                    or not re.fullmatch(r"[0-9a-f]{40}", item["source_commit_sha"])):
                raise SupervisorError("invalid or conflicting intake observation")
            seen.add(task_id)
            observations.append(item)
    return observations


def prepare_intake_result(supervisor_db: Path, delivery_db: Path, result: dict) -> dict:
    """Prepare first bootstrap messages for a successful, current local poll.

    The poll adapter owns source authentication. F003 owns task state and F002
    owns delivery. A queued message is not a claim or authorization to send.
    Repeated polling after a crash reuses the existing message ID; unknown and
    delivered rows are never reset. The future sender must revalidate task,
    manifest expiry, approval, mode and lease immediately before any UI effect.
    """
    if supervisor_db.resolve() == delivery_db.resolve():
        raise SupervisorError("state stores must be distinct")
    observations = _observations(result)
    counts = {"created": 0, "existing": 0, "skipped": 0, "blocked": 0}
    for item in observations:
        try:
            if item["supervisor_status"] != "ready":
                counts["skipped"] += 1
                continue
            task = get_task(supervisor_db, item["task_id"], include_payload=True)
            if task is None:
                raise SupervisorError("missing imported task")
            payload = task["payload"]
            if (not isinstance(payload, dict)
                    or payload.get("manifest_sha256") != item["manifest_sha256"]
                    or payload.get("source_commit_sha") != item["source_commit_sha"]):
                raise SupervisorError("intake receipt differs from stored task")
            if task["status"] != "ready" or task["attempt_count"] != 0:
                counts["skipped"] += 1
                continue
            queued = enqueue_ready_task(supervisor_db, delivery_db, task_id=item["task_id"])
            counts["created" if queued["created"] else "existing"] += 1
        except (SupervisorError, DeliveryError, OSError, sqlite3.Error):
            # Do not leak prompts, paths or exception text; continue other tasks.
            counts["blocked"] += 1
    return {"schema_version": "1", "status": "partial" if counts["blocked"] else "ok",
            **counts, "sessions_created": 0, "messages_sent": 0}
