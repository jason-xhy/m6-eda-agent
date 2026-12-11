"""One-shot B bootstrap delivery boundary; only a locally injected adapter may send.

No default transport, GUI implementation, CLI entry point or runner activation.
F003 and F002 claims must already have been acquired by the trusted caller.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from mac_companion import delivery, supervisor
from mac_orchestrator.chat_dispatch import bootstrap_message
from mac_orchestrator.github_inbox import PendingTask
from mac_orchestrator.registry import SESSION_REF, claim_session, get_session, transition_session
from mac_orchestrator.task import OrchestratorTaskError, parse_cloud_task

_EXPECTED_ERRORS = (delivery.DeliveryError, supervisor.SupervisorError,
                    OrchestratorTaskError, OSError, sqlite3.Error, ValueError, TypeError)


def _digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()


def bootstrap_receipt(session_ref: str, message_id: str, prompt_sha256: str) -> str:
    """Fingerprint the verified bootstrap binding recorded in F002."""
    return "bootstrap:" + _digest({"session_ref": session_ref, "message_id": message_id,
                                    "prompt_sha256": prompt_sha256})


def _result(status: str, code: str) -> dict:
    return {"schema_version": "1", "status": status, "code": code}


def _check_message(db: Path, message: dict, now: float) -> None:
    if (not isinstance(message, dict) or message.get("transport") != "chatgpt.ui"
            or not isinstance(message.get("message_id"), str)
            or type(message.get("attempt")) is not int or message["attempt"] < 1
            or not isinstance(message.get("payload"), dict)):
        raise delivery.DeliveryError("invalid delivery claim")
    row = delivery.get_delivery(db, message["message_id"])
    if (row is None or row["status"] != "sending" or row["transport"] != "chatgpt.ui"
            or row["attempts"] != message["attempt"]
            or row["payload_sha256"] != _digest(message["payload"])
            or row["payload_sha256"] != message.get("payload_sha256")
            or row["lease_until"] != message.get("lease_until")
            or row["lease_until"] is None or row["lease_until"] <= now):
        raise delivery.DeliveryError("delivery claim is no longer active")


def _context(tasks: Path, messages: Path, task_claim: dict, message: dict,
             manifest: PendingTask, now: float) -> float:
    """Check the original claims, current stores and authenticated manifest."""
    _check_message(messages, message, now)
    if not isinstance(task_claim, dict) or not isinstance(manifest, PendingTask):
        raise supervisor.SupervisorError("missing trusted task observation")
    task_id = task_claim.get("task_id")
    if not isinstance(task_id, str):
        raise supervisor.SupervisorError("missing task identity")
    task = supervisor.get_task(tasks, task_id, include_payload=True)
    if (task is None or task["status"] != "running" or task["attempt_count"] != 1
            or task_claim.get("attempt_count") != 1
            or not task.get("builder_id") or not task.get("workspace_id")
            or any(task[k] != task_claim.get(k) for k in
                   ("builder_id", "workspace_id", "payload_sha256"))
            or task["lease_until"] is None or task["lease_until"] <= now
            or (task["requires_approval"] and not task["approved_by"])):
        raise supervisor.SupervisorError("task claim is no longer active")
    expiry = validate_manifest_task(task, manifest, now)
    expected_id, expected = bootstrap_message(task)
    if message["payload"] != expected or message["message_id"] != expected_id:
        raise delivery.DeliveryError("bootstrap differs from active task")
    return min(expiry, task["lease_until"], message["lease_until"])


def validate_manifest_task(task: dict, manifest: PendingTask, now: float) -> float:
    """Recheck exact authenticated bytes and current stored scope; return expiry.

    Authentication belongs to the trusted inbox adapter, not this function.
    """
    if not isinstance(manifest, PendingTask) or not isinstance(task, dict):
        raise supervisor.SupervisorError("missing trusted task observation")
    task_id = task["task_id"]
    checked, digest = parse_cloud_task(manifest.raw_manifest,
                                       now=datetime.fromtimestamp(now, timezone.utc))
    payload = task["payload"]
    if (digest != manifest.manifest_sha256 or checked != manifest.task
            or checked["task_id"] != task_id
            or manifest.manifest_sha256 != payload.get("manifest_sha256")
            or manifest.source_commit_sha != payload.get("source_commit_sha")
            or checked["title"].strip() != task["title"]
            or checked["objective"].strip() != task["objective"]
            or checked["acceptance_criteria"] != task["acceptance_criteria"]
            or any(checked[k] != payload.get(k) for k in
                   ("repository", "branch", "mode", "session_backend", "allowed_tools",
                    "max_runtime_minutes", "max_tool_calls", "expires_at"))):
        raise supervisor.SupervisorError("manifest differs from active task")
    return datetime.fromisoformat(checked["expires_at"].replace("Z", "+00:00")).timestamp()


def deliver_claimed_bootstrap(tasks: Path, messages: Path, sessions: Path, *,
                              task_claim: dict, message: dict, manifest: PendingTask,
                              submit: Callable[..., dict],
                              clock: Callable[[], float] = time.time) -> dict:
    """Send at most once through a trusted, explicitly supplied adapter.

    The adapter MUST check authorization, Chat mode, account/quota, UI target
    and deadline before effects; verified means the visible submitted message
    and stable session locator were observed, not merely a menu click. A
    not_sent outcome must prove no session or message effect. Anything else
    is uncertain. The caller must not pass a fabricated manifest/adapter.
    No F003 completion or evaluation is performed here.
    """
    if not callable(submit) or len({p.resolve() for p in (tasks, messages, sessions)}) != 3:
        raise ValueError("distinct stores and explicit local adapter required")
    now = clock()
    if type(now) not in (float, int) or not math.isfinite(now) or now < 0:
        raise ValueError("invalid clock")
    try:
        _check_message(messages, message, now)
    except _EXPECTED_ERRORS:
        return _result("blocked", "INVALID_DELIVERY_CLAIM")
    key = {"message_id": message["message_id"], "attempt": message["attempt"]}
    task_id = None

    def quarantine(code: str) -> dict:
        # A crash between these independent writes is safe: creating/unknown
        # sessions are not recreated, and expired F002 claims quarantine.
        try:
            if task_id is not None:
                row = get_session(sessions, task_id)
                if row is not None and row["session_state"] in ("creating", "created", "bound"):
                    transition_session(sessions, task_id=task_id, session_state="unknown",
                                       error_code=code)
        except _EXPECTED_ERRORS:
            pass
        try:
            delivery.mark_ambiguous(messages, **key, error_code=code, now=clock())
        except _EXPECTED_ERRORS:
            return _result("recovery_required", code)
        return _result("unknown", code)

    def reject(code: str) -> dict:
        try:
            delivery.retry_definite_failure(messages, **key, error_code=code,
                                            max_attempts=1, now=clock())
        except _EXPECTED_ERRORS:
            return _result("recovery_required", code)
        return _result("blocked", code)

    try:
        _context(tasks, messages, task_claim, message, manifest, now)
        task_id = task_claim["task_id"]
    except _EXPECTED_ERRORS:
        return reject("BOOTSTRAP_PREFLIGHT_FAILED")

    try:
        claim_session(sessions, task_id=task_id, manifest_sha256=manifest.manifest_sha256)
        row = get_session(sessions, task_id)
        if row is None or row["session_state"] != "registered":
            return _result("recovery_required", "SESSION_RECONCILIATION_REQUIRED")
        # A concurrent caller that loses this transition must not mutate
        # another caller's in-flight session or delivery lease.
        transition_session(sessions, task_id=task_id, session_state="creating")
    except _EXPECTED_ERRORS:
        return _result("recovery_required", "SESSION_RESERVATION_FAILED")

    try:
        deadline = _context(tasks, messages, task_claim, message, manifest, clock())
    except _EXPECTED_ERRORS:
        return quarantine("CLAIM_CHANGED_BEFORE_SEND")
    prompt = message["payload"]["prompt"]
    prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    try:
        observed = submit(task_id=task_id, message_id=key["message_id"],
                          prompt=prompt, deadline=deadline)
    except Exception:
        return quarantine("SUBMIT_OUTCOME_UNKNOWN")
    if not isinstance(observed, dict) or observed.get("schema_version") != "1":
        return quarantine("INVALID_SEND_OBSERVATION")
    if observed == {"schema_version": "1", "outcome": "not_sent"}:
        try:
            transition_session(sessions, task_id=task_id, session_state="blocked",
                               error_code="NO_EFFECT_CONFIRMED")
        except _EXPECTED_ERRORS:
            return quarantine("SESSION_RECORD_FAILED")
        return reject("NO_EFFECT_CONFIRMED")
    ref = observed.get("session_ref")
    if (set(observed) != {"schema_version", "outcome", "session_ref", "message_id", "prompt_sha256"}
            or observed.get("outcome") != "verified" or not isinstance(ref, str)
            or not SESSION_REF.fullmatch(ref) or observed.get("message_id") != key["message_id"]
            or observed.get("prompt_sha256") != prompt_hash):
        return quarantine("SEND_RECEIPT_UNVERIFIED")
    try:
        transition_session(sessions, task_id=task_id, session_state="created", session_ref=ref)
        transition_session(sessions, task_id=task_id, session_state="bound")
        receipt = bootstrap_receipt(ref, key["message_id"], prompt_hash)
        delivery.acknowledge(messages, **key, receipt=receipt, now=clock())
    except _EXPECTED_ERRORS:
        return quarantine("SEND_RECEIPT_PERSISTENCE_FAILED")
    return _result("delivered", "VERIFIED_BOOTSTRAP_RECEIPT")
