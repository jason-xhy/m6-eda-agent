"""Local trust boundary for D004 result provenance."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Callable

from mac_orchestrator.receipt_scope import validate_calls
from mac_orchestrator.result_contract import (
    DIGEST, EQUIVALENT_PROOF_VERSION, NATIVE_PROOF_VERSION, SESSION_REF,
)
from mac_orchestrator.task import ALLOWED_TOOLS, SHA

RESULT_VERSION = "3"
EQUIVALENT_RESULT_VERSION = "4"
MAX_RESULT_BYTES = 256_000
MAX_PROOF_BYTES = 32_768


class PolicyError(ValueError):
    """Current tool policy provenance could not be established."""


@dataclass(frozen=True)
class ResultPolicy:
    """Trusted local composition, never constructed from a task or result.

    Lookup supplies candidate wire and opaque proof from an independent source.
    Verify authenticates pre-send controls and the post-run exact result.
    For v3 it must independently establish that the execution boundary,
    call limits and cancellation covered the route before protected work.
    It authenticates the unique delivery correlation and, for the exact
    result, the isolation of every additional operation and independence
    from those operations. It may make these claims only from independently
    verified evidence. Neither hook may call the corroboration readers or
    the remote outbox. Lookup returns
    None for an absent proposal; verification returns None for untrusted proof.
    Both raise OSError for I/O failures. The verifier must use its current
    local trust policy, including any issuer revocations.
    proof_version selects first capture. The current verifier decides whether
    to trust each stored result/proof pair using its recorded format.
    There is no ordinary-Chat implementation of this authority.
    """

    lookup: Callable[[dict], tuple[bytes, bytes] | None]
    verify: Callable[[bytes], dict | None]
    read_chat: Callable
    read_mac: Callable
    proof_version: str = NATIVE_PROOF_VERSION

    def require_readers(self, chat, mac):
        if chat is not self.read_chat or mac is not self.read_mac:
            raise PolicyError("result readers differ from trusted configuration")
        for reader in (chat, mac):
            adapter = getattr(reader, "__self__", reader)
            if not callable(reader) or getattr(adapter, "enabled", None) is False:
                raise PolicyError("a required result reader is disabled")


def _wire(envelope: dict) -> bytes:
    return json.dumps(envelope, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def result_wire(binding: dict, native_request_sha256: str, calls: list) -> bytes:
    return _wire({"schema_version": RESULT_VERSION, "binding": binding,
                  "native_request_sha256": native_request_sha256, "calls": calls})


def equivalent_result_wire(binding: dict, delivery_id_sha256: str, calls: list) -> bytes:
    return _wire({"schema_version": EQUIVALENT_RESULT_VERSION, "binding": binding,
                  "delivery_id_sha256": delivery_id_sha256, "calls": calls})


@dataclass(frozen=True)
class VerifiedResult:
    binding: dict
    proof_version: str
    correlation: str
    effective_tools: frozenset
    allowed_tools: frozenset
    limit: int
    isolated_operations_sha256: str | None = None


def _is_digest(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def _tool_set(value):
    if (not isinstance(value, list) or not value
            or any(not isinstance(tool, str) or tool not in ALLOWED_TOOLS for tool in value)
            or len(set(value)) != len(value)):
        raise PolicyError("invalid tool inventory")
    return frozenset(value)


def verify_result(wire, proof, *, task_id, attempt, verify):
    """Authenticate the exact wire and return its binding, effective set and policy."""
    if (not callable(verify) or not isinstance(proof, bytes)
            or not 0 < len(proof) <= MAX_PROOF_BYTES
            or not isinstance(wire, bytes) or not 0 < len(wire) <= MAX_RESULT_BYTES):
        raise PolicyError("result proof absent or invalid")
    envelope = json.loads(wire)
    version = envelope.get("schema_version") if isinstance(envelope, dict) else None
    if version == RESULT_VERSION:
        correlation_field, proof_version = "native_request_sha256", NATIVE_PROOF_VERSION
    elif version == EQUIVALENT_RESULT_VERSION:
        correlation_field, proof_version = "delivery_id_sha256", EQUIVALENT_PROOF_VERSION
    else:
        raise PolicyError("unsupported result envelope")
    if set(envelope) != {"schema_version", "binding", correlation_field, "calls"} or wire != _wire(envelope):
        raise PolicyError("unsupported result envelope")
    binding = envelope["binding"]
    correlation = envelope[correlation_field]
    if not _is_digest(correlation):
        raise PolicyError("invalid result correlation")
    pins = {"session_ref": SESSION_REF, "source_commit_sha": SHA,
            "manifest_sha256": DIGEST, "prompt_sha256": DIGEST}
    if (not isinstance(binding, dict)
            or set(binding) != set(pins) | {"task_id", "attempt", "delivery_attempt",
                                           "message_id", "bootstrap_receipt"}
            or binding["task_id"] != task_id or type(binding["attempt"]) is not int
            or binding["attempt"] != attempt or type(binding["delivery_attempt"]) is not int
            or binding["delivery_attempt"] < 1
            or any(not isinstance(binding[k], str) or not pattern.fullmatch(binding[k])
                   for k, pattern in pins.items())
            or any(not isinstance(binding[k], str) or not binding[k]
                   for k in ("message_id", "bootstrap_receipt"))):
        raise PolicyError("invalid result binding")
    claims = verify(proof)
    if (not isinstance(claims, dict) or set(claims) != {"schema_version", "pre_send", "post_run"}
            or claims["schema_version"] != proof_version):
        raise PolicyError("missing authenticated request evidence")
    pre, post = claims["pre_send"], claims["post_run"]
    pre_fields = {"binding", "allowed_tools", "max_tool_calls"}
    post_fields = {correlation_field, "result_sha256"}
    if proof_version == NATIVE_PROOF_VERSION:
        pre_fields |= {correlation_field, "effective_tools"}
    else:
        pre_fields |= {"execution_boundary", "limits_and_cancellation"}
        post_fields |= {"isolated_operations_sha256", "result_independent"}
    if (not isinstance(pre, dict) or set(pre) != pre_fields
            or not isinstance(pre["binding"], dict)
            or type(pre["binding"].get("attempt")) is not int
            or type(pre["binding"].get("delivery_attempt")) is not int
            or pre["binding"] != binding):
        raise PolicyError("pre-send proof does not bind the attempt")
    if (not isinstance(post, dict) or set(post) != post_fields
            or post[correlation_field] != correlation
            or post["result_sha256"] != hashlib.sha256(wire).hexdigest()):
        raise PolicyError("post-run proof does not bind the exact result")
    allowed = _tool_set(pre["allowed_tools"])
    limit = pre["max_tool_calls"]
    isolated_operations = None
    if proof_version == NATIVE_PROOF_VERSION:
        if pre[correlation_field] != correlation:
            raise PolicyError("pre-send proof does not bind the request")
        effective = _tool_set(pre["effective_tools"])
        rows = envelope["calls"]
    else:
        isolated_operations = post["isolated_operations_sha256"]
        if (pre["execution_boundary"] is not True or pre["limits_and_cancellation"] is not True
                or post["result_independent"] is not True or not _is_digest(isolated_operations)):
            raise PolicyError("execution enforcement or result independence is unverified")
        effective = allowed
        rows = _outcome_receipts(envelope["calls"])
    if not effective <= allowed or type(limit) is not int or not 1 <= limit <= 500:
        raise PolicyError("effective tool inventory or calls exceed policy")
    calls = validate_calls(rows, effective, limit)
    if list(calls) != sorted(calls):
        raise PolicyError("attested calls are not in canonical order")
    return VerifiedResult(binding, proof_version, correlation, effective, allowed, limit,
                          isolated_operations)


def _outcome_receipts(calls):
    if not isinstance(calls, list) or len(calls) > 500:
        raise PolicyError("invalid full-result call list")
    rows = []
    for entry in calls:
        if not isinstance(entry, dict) or not _is_digest(entry.get("result_sha256")):
            raise PolicyError("missing complete result digest")
        rows.append({key: value for key, value in entry.items() if key != "result_sha256"})
    return rows
