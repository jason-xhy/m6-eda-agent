"""Explicit local entry point for one authenticated D004 B dispatch."""
from __future__ import annotations

import math
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from mac_companion.delivery import DeliveryError
from mac_companion.supervisor import SupervisorError
from mac_orchestrator.chat_dispatch import enqueue_ready_task
from mac_orchestrator.dispatch_once import dispatch_bootstrap_once
from mac_orchestrator.github_inbox import InboxError, PendingTask
from mac_orchestrator.supervisor_intake import import_cloud_task
from mac_orchestrator.task import SHA, TASK_ID, parse_cloud_task


def dispatch_once(tasks: Path, messages: Path, sessions: Path, *, task_id: str,
                  builder_id: str, workspace_id: str, enabled: bool = False,
                  fetch_pending: Callable | None = None, submit: Callable | None = None,
                  availability: Callable[[], str] | None = None,
                  clock: Callable[[], float] = time.time) -> dict:
    """Import, prepare and dispatch only the explicitly selected task.

    The operator supplies the trusted inbox and local Chat adapter. The adapter
    owns UI serialization, authorization/quota checks and receipt observation.
    No configuration data or manifest field can install or select an adapter.
    """
    if enabled is not True:
        return {"schema_version": "1", "status": "disabled", "code": "DISPATCH_DISABLED"}
    if (not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id)
            or not callable(fetch_pending) or not callable(submit)
            or len({p.resolve() for p in (tasks, messages, sessions)}) != 3):
        raise ValueError("exact task, distinct stores and explicit adapters required")

    try:
        observed = fetch_pending()
        if not isinstance(observed, list) or len(observed) > 50:
            raise InboxError("invalid inbox observation batch")
        matches = [item for item in observed if isinstance(item, PendingTask)
                   and isinstance(item.task, dict) and item.task.get("task_id") == task_id]
        if not matches:
            return {"schema_version": "1", "status": "skipped", "code": "TASK_NOT_OBSERVED"}
        if len(matches) != 1:
            raise InboxError("ambiguous exact task observation")
        manifest = matches[0]
        now = clock()
        if type(now) not in (int, float) or not math.isfinite(now) or now < 0:
            raise ValueError("invalid clock")
        task, digest = parse_cloud_task(manifest.raw_manifest,
                                        now=datetime.fromtimestamp(now, timezone.utc))
        if (task != manifest.task or digest != manifest.manifest_sha256
                or not isinstance(manifest.source_commit_sha, str)
                or not SHA.fullmatch(manifest.source_commit_sha)
                or manifest.path != f"inbox/{task_id}.json"):
            raise InboxError("task observation does not match manifest")
        imported, _ = import_cloud_task(tasks, task=task, manifest_sha256=digest,
                                       source_commit_sha=manifest.source_commit_sha)
        if imported["status"] != "ready" or imported["attempt_count"] != 0:
            return {"schema_version": "1", "status": "skipped", "code": "TASK_NOT_FIRST_READY"}
        enqueue_ready_task(tasks, messages, task_id=task_id, now=now)
    except (InboxError, SupervisorError, DeliveryError, OSError, ValueError,
            TypeError, OverflowError, sqlite3.Error):
        return {"schema_version": "1", "status": "blocked", "code": "DISPATCH_PREPARATION_FAILED"}

    def submit_for_attempt(**request):
        return submit(**request, attempt=1, manifest_sha256=digest,
                      source_commit_sha=manifest.source_commit_sha)

    return dispatch_bootstrap_once(tasks, messages, sessions, manifest=manifest,
                                   builder_id=builder_id, workspace_id=workspace_id,
                                   submit=submit_for_attempt, availability=availability, clock=clock)
