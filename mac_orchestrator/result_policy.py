"""Local trust boundary for D004 result provenance."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Callable

from mac_orchestrator.receipt_scope import validate_calls
from mac_orchestrator.result_contract import DIGEST, SESSION_REF
from mac_orchestrator.task import ALLOWED_TOOLS, SHA

RESULT_VERSION = "3"
PROOF_VERSION = "2"
MAX_RESULT_BYTES = 256_000
MAX_PROOF_BYTES = 32_768


class PolicyError(ValueError):
    """Current tool policy provenance could not be established."""


@dataclass(frozen=True)
class ResultPolicy:
    """Trusted local composition, never constructed from a task or result.

    Lookup supplies candidate wire and opaque proof from an independent source.
    Verify authenticates both a pre-send complete effective tool inventory
    and a post-run exact result for the same request. Verify is responsible
    for evidence origin, chronology and current issuer authorization. Neither hook
    may call the corroboration readers or the remote outbox. Lookup returns
    None for an absent proposal; verification returns None for untrusted proof.
    Both raise OSError for I/O failures. The verifier must use its current
    local trust policy, including any issuer revocations.
    There is no ordinary-Chat implementation of this authority.
    """

    lookup: Callable[[dict], tuple[bytes, bytes] | None]
    verify: Callable[[bytes], dict | None]
    read_chat: Callable
    read_mac: Callable

    def require_readers(self, chat, mac):
        if chat is not self.read_chat or mac is not self.read_mac:
            raise PolicyError("result readers differ from trusted configuration")
        for reader in (chat, mac):
            adapter = getattr(reader, "__self__", reader)
            if not callable(reader) or getattr(adapter, "enabled", None) is False:
                raise PolicyError("a required result reader is disabled")


def result_wire(binding: dict, native_request_sha256: str, calls: list) -> bytes:
    return json.dumps({"schema_version": RESULT_VERSION, "binding": binding,
                       "native_request_sha256": native_request_sha256, "calls": calls},
                      ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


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
    if (not isinstance(envelope, dict) or set(envelope) != {
            "schema_version", "binding", "native_request_sha256", "calls"}
            or envelope["schema_version"] != RESULT_VERSION
            or wire != result_wire(envelope["binding"], envelope["native_request_sha256"],
                                   envelope["calls"])):
        raise PolicyError("unsupported result envelope")
    binding = envelope["binding"]
    request = envelope["native_request_sha256"]
    if not isinstance(request, str) or not DIGEST.fullmatch(request):
        raise PolicyError("invalid native request binding")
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
            or claims["schema_version"] != PROOF_VERSION):
        raise PolicyError("missing authenticated request evidence")
    pre, post = claims["pre_send"], claims["post_run"]
    if (not isinstance(pre, dict) or set(pre) != {"binding", "native_request_sha256",
                                                  "effective_tools", "allowed_tools", "max_tool_calls"}
            or not isinstance(pre["binding"], dict)
            or type(pre["binding"].get("attempt")) is not int
            or type(pre["binding"].get("delivery_attempt")) is not int
            or pre["binding"] != binding or pre["native_request_sha256"] != request):
        raise PolicyError("pre-send proof does not bind the request and attempt")
    if (not isinstance(post, dict) or set(post) != {"native_request_sha256", "result_sha256"}
            or post["native_request_sha256"] != request
            or post["result_sha256"] != hashlib.sha256(wire).hexdigest()):
        raise PolicyError("post-run proof does not bind the exact result")
    effective = _tool_set(pre["effective_tools"])
    allowed = _tool_set(pre["allowed_tools"])
    limit = pre["max_tool_calls"]
    if not effective <= allowed or type(limit) is not int or not 1 <= limit <= 500:
        raise PolicyError("effective tool inventory or calls exceed policy")
    calls = validate_calls(envelope["calls"], effective, limit)
    if list(calls) != sorted(calls):
        raise PolicyError("attested calls are not in canonical order")
    return binding, request, effective, allowed, limit
