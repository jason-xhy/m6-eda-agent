"""One bounded bootstrap dispatch for an authenticated first-attempt task.

The local runtime must supply the reviewed adapter and trusted inbox observation.
No autonomous GUI sender, network entry point or deployment is included.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from pathlib import Path
from typing import Callable

from mac_companion import delivery, supervisor
from mac_orchestrator.chat_dispatch import bootstrap_message
from mac_orchestrator.github_inbox import PendingTask
from mac_orchestrator.registry import get_session
from mac_orchestrator.session_delivery import (
    deliver_claimed_bootstrap, validate_local_target, validate_manifest_task,
)
from mac_orchestrator.task import OrchestratorTaskError

_EXPECTED = (delivery.DeliveryError, supervisor.SupervisorError,
             OrchestratorTaskError, OSError, sqlite3.Error, ValueError, TypeError)


def _out(status: str, code: str) -> dict:
    return {"schema_version": "1", "status": status, "code": code}


def _stamp(clock: Callable[[], float]) -> float:
    value = clock()
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("invalid clock")
    return float(value)


def dispatch_bootstrap_once(tasks: Path, messages: Path, sessions: Path, *,
                            manifest: PendingTask, builder_id: str, workspace_id: str,
                            submit: Callable[..., dict], clock: Callable[[], float] = time.time,
                            availability: Callable[[], str] | None = None,
                            local_target: str | None = None,
                            task_lease_seconds: int = 300,
                            delivery_lease_seconds: int = 120) -> dict:
    """Match one authenticated manifest to its exact ready task and queued message.

    Claims are separate durable transactions. Claim the delivery first; if the
    task cannot be acquired, never invoke the adapter. Crashes and uncertain
    claim persistence remain fenced by the existing watchdog. This function
    does not renew execution leases, reconcile unknown sends, or complete tasks.
    The operator must provide the trusted local adapter and valid authorization;
    manifest data cannot choose an executable or a backend.
    An optional adapter availability probe may defer a first send without claiming it.
    """
    if len({p.resolve() for p in (tasks, messages, sessions)}) != 3 or not callable(submit):
        raise ValueError("distinct stores and explicit local adapter required")
    if local_target is not None:
        validate_local_target(local_target)
    if type(task_lease_seconds) is not int or not 30 <= task_lease_seconds <= 86400:
        raise ValueError("invalid task lease duration")
    if type(delivery_lease_seconds) is not int or not 5 <= delivery_lease_seconds <= 3600:
        raise ValueError("invalid delivery lease duration")
    try:
        now = _stamp(clock)
        if not isinstance(manifest, PendingTask) or not isinstance(manifest.task, dict):
            return _out("blocked", "INVALID_MANIFEST")
        task_id = manifest.task.get("task_id")
        if not isinstance(task_id, str):
            return _out("blocked", "INVALID_MANIFEST")
        task = supervisor.get_task(tasks, task_id, include_payload=True)
        if (task is None or task["status"] != "ready" or task["attempt_count"] != 0
                or (task["requires_approval"] and not task["approved_by"])):
            return _out("skipped", "TASK_NOT_FIRST_READY")
        expiry = validate_manifest_task(task, manifest, now)
        session = get_session(sessions, task_id)
        if session is not None and session["session_state"] != "registered":
            return _out("recovery_required", "SESSION_RECONCILIATION_REQUIRED")
        message_id, payload = bootstrap_message(task)
        digest = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                            separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
        observation = "available" if availability is None else availability()
        now = _stamp(clock)
        if expiry <= now:
            return _out("blocked", "MANIFEST_EXPIRED")
        if observation in ("AUTH_UNAVAILABLE", "QUOTA_EXHAUSTED"):
            if delivery.record_pending_reason(messages, message_id=message_id, transport="chatgpt.ui",
                                              expected_payload_sha256=digest, reason=observation, now=now):
                return _out("queued", observation)
            return _out("skipped", "EXACT_MESSAGE_NOT_AVAILABLE")
        if observation != "available":
            return _out("blocked", "INVALID_AVAILABILITY_OBSERVATION")
    except _EXPECTED:
        return _out("blocked", "BOOTSTRAP_PREFLIGHT_FAILED")

    try:
        message = delivery.claim_next(messages, transport="chatgpt.ui",
                                      target_message_id=message_id,
                                      expected_payload_sha256=digest,
                                      now=_stamp(clock), lease_seconds=delivery_lease_seconds)
    except _EXPECTED:
        return _out("recovery_required", "MESSAGE_CLAIM_UNCERTAIN")
    if message is None:
        return _out("skipped", "EXACT_MESSAGE_NOT_AVAILABLE")
    key = {"message_id": message_id, "attempt": message["attempt"]}

    def no_send(code: str) -> dict:
        try:
            delivery.retry_definite_failure(messages, **key, error_code=code,
                                            now=_stamp(clock), max_attempts=1)
        except _EXPECTED:
            return _out("recovery_required", code)
        return _out("blocked", code)

    try:
        now = _stamp(clock)
        if now >= min(expiry, message["lease_until"]):
            return no_send("CLAIM_WINDOW_EXPIRED")
        # Claim only the task represented by the exact queue item. Never claim
        # a higher-priority unrelated F003 task when this task becomes unavailable.
        claimed = supervisor.claim_next(tasks, builder_id=builder_id, workspace_id=workspace_id,
                                        target_task_id=task_id,
                                        expected_payload_sha256=task["payload_sha256"],
                                        expected_attempt_count=0,
                                        now=now, lease_seconds=min(task_lease_seconds,
                                            task["payload"]["max_runtime_minutes"] * 60))
    except _EXPECTED:
        # The task transaction might already have committed. Never send or
        # claim again; the watchdog can expire either surviving lease.
        return _out("recovery_required", "TASK_CLAIM_UNCERTAIN")
    if claimed is None:
        return no_send("EXACT_TASK_NOT_AVAILABLE")
    return deliver_claimed_bootstrap(tasks, messages, sessions, task_claim=claimed,
                                     message=message, manifest=manifest, submit=submit,
                                     clock=clock, local_target=local_target)
