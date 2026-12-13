"""Verify Chat and Mac evidence against the current D004 bootstrap attempt."""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from mac_companion.delivery import DeliveryError, get_delivery
from mac_companion.supervisor import SupervisorError, fence_running_attempt, get_task
from mac_orchestrator.chat_dispatch import bootstrap_message
from mac_orchestrator.receipt_scope import attempt_scope, digest, validate_calls
from mac_orchestrator.registry import fence_bound_session, get_session
from mac_orchestrator.result_contract import (
    CompleteChatObservation, DeliveredResultObservation, DIGEST, EQUIVALENT_PROOF_VERSION,
    SESSION_REF, sealed_result_calls,
)
from mac_orchestrator.result_outbox import OutboxError, load_result, result_path, store_result
from mac_orchestrator.result_policy import (
    PolicyError, ResultPolicy, equivalent_result_wire, result_wire, verify_result,
)
from mac_orchestrator.session_delivery import bootstrap_receipt
from mac_orchestrator.task import ALLOWED_TOOLS, SHA, OrchestratorTaskError

class EvidenceError(ValueError):
    """The stored attempt or supplied observations cannot be verified."""


def _wire(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def _fullmatch(value: object, pattern=DIGEST) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _context(tasks, messages, sessions, task_id, attempt, now):
    task = get_task(tasks, task_id, include_payload=True)
    if (type(now) not in (float, int) or not math.isfinite(now) or now < 0
            or attempt != 1 or task is None or task["status"] != "running"
            or task["attempt_count"] != attempt or task["lease_until"] is None
            or task["lease_until"] <= now or not task["builder_id"] or not task["workspace_id"]
            or (task["requires_approval"] and not task["approved_by"])):
        raise EvidenceError("no active bootstrap attempt")
    payload = task["payload"]
    manifest_digest = payload.get("manifest_sha256")
    source_commit = payload.get("source_commit_sha")
    if not _fullmatch(manifest_digest) or not _fullmatch(source_commit, SHA):
        raise EvidenceError("missing task source pins")
    session = get_session(sessions, task_id)
    if (session is None or session["session_state"] != "bound"
            or session["backend"] != "chatgpt_ui" or session["manifest_sha256"] != manifest_digest
            or not _fullmatch(session["session_ref"], SESSION_REF)):
        raise EvidenceError("no matching bound Chat session")
    session_ref = session["session_ref"]
    message_id, expected = bootstrap_message(task)
    prompt_digest = hashlib.sha256(expected["prompt"].encode("utf-8")).hexdigest()
    receipt = bootstrap_receipt(session_ref, message_id, prompt_digest)
    delivery = get_delivery(messages, message_id)
    if (delivery is None or delivery["status"] != "delivered"
            or delivery["transport"] != "chatgpt.ui" or delivery["receipt"] != receipt
            or delivery["attempts"] < 1
            or delivery["payload_sha256"] != hashlib.sha256(_wire(expected)).hexdigest()):
        raise EvidenceError("no matching delivered bootstrap")
    limit = payload.get("max_tool_calls")
    tools = frozenset(payload["allowed_tools"])
    if type(limit) is not int or not 1 <= limit <= 500 or not tools <= ALLOWED_TOOLS:
        raise EvidenceError("invalid attempt tool policy")
    binding = {"task_id": task_id, "attempt": attempt, "session_ref": session_ref,
               "message_id": message_id, "delivery_attempt": delivery["attempts"],
               "manifest_sha256": manifest_digest, "source_commit_sha": source_commit,
               "prompt_sha256": prompt_digest, "bootstrap_receipt": receipt}
    return binding, task["lease_until"], tools, limit, (task["builder_id"], task["workspace_id"])


def _calls(report: dict, binding: dict, tools: frozenset, limit: int) -> dict:
    if (not isinstance(report, dict) or set(report) != {"schema_version", "binding", "calls"}
            or report["schema_version"] != "1" or not isinstance(report["binding"], dict)
            or type(report["binding"].get("attempt")) is not int
            or type(report["binding"].get("delivery_attempt")) is not int
            or report["binding"] != binding):
        raise EvidenceError("observation binding differs from stored attempt")
    try:
        return validate_calls(report["calls"], tools, limit)
    except ValueError as exc:
        raise EvidenceError(str(exc)) from exc


def corroborate_once(binding, request, deadline, tools, limit, *, read_chat, read_mac, clock=time.time):
    """Compare the two receipt sources without changing task or outbox state."""
    chat = read_chat(dict(binding), deadline)
    if chat is None:
        return None
    if not isinstance(chat, CompleteChatObservation) or chat.native_request_sha256 != request:
        raise EvidenceError("missing complete Chat observation or native request mismatch")
    chat_calls = _calls(chat.receipts, binding, tools, limit)
    if clock() >= deadline:
        raise EvidenceError("evidence read exceeded lease")
    mac = read_mac(dict(binding), deadline)
    if mac is None:
        return None
    if chat_calls != _calls(mac, binding, tools, limit):
        raise EvidenceError("Chat and Mac tool observations disagree")
    if clock() >= deadline:
        raise EvidenceError("evidence read exceeded lease")
    return [chat_calls[key] for key in sorted(chat_calls)]


def _corroborate_delivery(verified, deadline, *, read_chat, read_mac, clock):
    binding = verified.binding
    delivery = read_chat(dict(binding), deadline)
    if delivery is None:
        return None
    if (not isinstance(delivery, DeliveredResultObservation)
            or not isinstance(delivery.binding, dict)
            or any(type(delivery.binding.get(key)) is not int for key in ("attempt", "delivery_attempt"))
            or delivery.binding != binding or delivery.delivery_id_sha256 != verified.correlation):
        raise EvidenceError("independent delivery differs from the verified attempt")
    extra = delivery.additional_operations
    if (not isinstance(extra, tuple)
            or any(not _fullmatch(identifier) for identifier in extra)
            or len(set(extra)) != len(extra)
            or digest(sorted(extra)) != verified.isolated_operations_sha256):
        raise EvidenceError("additional operations differ from the verified isolation evidence")
    if clock() >= deadline:
        raise EvidenceError("delivery read exceeded lease")
    scope = attempt_scope(*(binding[field] for field in
                            ("task_id", "attempt", "manifest_sha256", "source_commit_sha")))
    snapshot = read_mac(scope)
    if clock() >= deadline:
        raise EvidenceError("sealed evidence read exceeded lease")
    if snapshot is None:
        return None
    calls = sealed_result_calls(binding, delivery.outcomes, snapshot,
                                verified.allowed_tools, verified.limit)
    return equivalent_result_wire(binding, verified.correlation, calls)


def collect_once(tasks: Path, messages: Path, sessions: Path, outbox: Path, *,
                 task_id: str, attempt: int, enabled: bool = False,
                 read_chat: Callable | None = None, read_mac: Callable | None = None,
                 policy: ResultPolicy | None = None,
                 clock: Callable[[], float] = time.time) -> dict:
    """Capture corroborated evidence under an explicitly trusted local policy.

    For proof v2, both readers receive (binding, deadline). The Chat reader
    covers the complete native turn and the Mac reader returns the native
    receipt observation. For proof v3, the delivery reader receives
    (binding, deadline) and returns a DeliveredResultObservation. A's snapshot
    reader receives (scope) and returns terminal receipt/digest pairs once
    the scope is sealed and drained.

    Lookup keys cannot establish provenance. Readers independently verify
    source identity, binding and call IDs without triggering new operations.
    Readers return None when observations are pending and raise OSError on
    I/O failure. The selected version governs first capture. A saved pair
    is verified under current trust without invoking either reader.
    """
    if enabled is not True:
        return {"schema_version": "1", "status": "disabled"}
    if len({p.resolve() for p in (tasks, messages, sessions, outbox)}) != 4:
        raise ValueError("distinct stores required")
    try:
        result_path(task_id, attempt)
        if not isinstance(policy, ResultPolicy):
            raise PolicyError("no trusted result policy source")
        policy.require_readers(read_chat, read_mac)
        saved = load_result(outbox, task_id=task_id, attempt=attempt)
        if saved is not None:
            verify_result(saved.wire, saved.proof, task_id=task_id, attempt=attempt, verify=policy.verify)
            return {"schema_version": "1", "status": "already_captured", "result_sha256": saved.digest}
        before = _context(tasks, messages, sessions, task_id, attempt, clock())
        binding, deadline, tools, limit, (builder, workspace) = before
        proposed = policy.lookup(dict(binding))
        if proposed is None:
            raise PolicyError("no trusted proof for the delivered bootstrap")
        wire, proof = proposed
        verified = verify_result(wire, proof, task_id=task_id, attempt=attempt, verify=policy.verify)
        if (verified.proof_version != policy.proof_version or verified.binding != binding
                or verified.allowed_tools != tools or verified.limit != limit
                or clock() >= deadline):
            raise PolicyError("result proof differs from the active attempt")
        if verified.proof_version == EQUIVALENT_PROOF_VERSION:
            corroborated = _corroborate_delivery(verified, deadline,
                                               read_chat=read_chat, read_mac=read_mac, clock=clock)
        else:
            calls = corroborate_once(binding, verified.correlation, deadline,
                                     verified.effective_tools, limit, read_chat=read_chat,
                                     read_mac=read_mac, clock=clock)
            corroborated = None if calls is None else result_wire(binding, verified.correlation, calls)
        if corroborated is None:
            return {"schema_version": "1", "status": "pending"}
        if before != _context(tasks, messages, sessions, task_id, attempt, clock()):
            raise EvidenceError("attempt changed during evidence collection")
        if wire != corroborated:
            raise PolicyError("corroborated evidence differs from the attested result")

        @contextmanager
        def write_fence():
            # Acquisition: outbox (in store_result), B session, then F003.
            with fence_bound_session(sessions, task_id=task_id,
                                     manifest_sha256=binding["manifest_sha256"],
                                     session_ref=binding["session_ref"]), \
                 fence_running_attempt(tasks, task_id=task_id, attempt=attempt,
                                       builder_id=builder, workspace_id=workspace,
                                       lease_until=deadline, clock=clock) as check_deadline:
                yield check_deadline

        created, digest = store_result(outbox, task_id=task_id, attempt=attempt, wire=wire,
                                       proof=proof, write_fence=write_fence)
    except (EvidenceError, OutboxError, OrchestratorTaskError, DeliveryError, SupervisorError,
            OSError, sqlite3.Error, TypeError, ValueError, KeyError, OverflowError, RecursionError):
        return {"schema_version": "1", "status": "blocked", "code": "RESULT_UNVERIFIED"}
    return {"schema_version": "1", "status": "captured" if created else "already_captured",
            "result_sha256": digest}
