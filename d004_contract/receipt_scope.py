"""Shared D004 correlation fields. No transport or task-state dependencies."""
import hashlib
import json
import re
from typing import Protocol

HEX = re.compile(r"[0-9a-f]{64}")
RECEIPT_FIELDS = {"schema_version", "scope", "call"}
_CALL_FIELDS = {"call_id_sha256", "tool", "parameters_sha256", "status", "exit_code", "stdout_sha256"}
_NO_EXIT = {"timeout", "unavailable", "local_error"}


class ReceiptSourceV1(Protocol):
    """Read native v1 receipts for the attempt authorized by the composition.

    An empty list means no receipts. Unavailable or incomplete evidence raises
    OSError. The source offers neither admission nor ledger access.
    """

    def __call__(self, scope: str) -> list[dict]: ...


def _is_digest(value):
    return isinstance(value, str) and HEX.fullmatch(value) is not None


def validate_calls(rows, tools, limit):
    """Validate sanitized calls and index them by the shared invocation digest."""
    if not isinstance(rows, list) or not 1 <= len(rows) <= limit:
        raise ValueError("missing or excess tool calls")
    by_id = {}
    for row in rows:
        if (not isinstance(row, dict) or set(row) != _CALL_FIELDS
                or not _is_digest(row["call_id_sha256"])
                or not _is_digest(row["parameters_sha256"])
                or not isinstance(row["tool"], str) or row["tool"] not in tools
                or row["call_id_sha256"] in by_id):
            raise ValueError("invalid, duplicate, or disallowed call")
        status, code, stdout = row["status"], row["exit_code"], row["stdout_sha256"]
        if not isinstance(status, str) or (stdout is not None and not _is_digest(stdout)):
            raise ValueError("invalid result fields")
        if status == "success":
            valid = type(code) is int and code == 0 and stdout is not None
        elif status == "command_failed":
            valid = type(code) is int and -(2**31) <= code < 2**31 and code != 0 and stdout is not None
        else:
            valid = status in _NO_EXIT and code is None
        if not valid:
            raise ValueError("inconsistent tool disposition")
        by_id[row["call_id_sha256"]] = dict(row)
    return by_id


def canonical_bytes(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def digest(data):
    return hashlib.sha256(canonical_bytes(data)).hexdigest()


def attempt_scope(task_id, attempt, manifest_sha256, source_commit_sha):
    return digest(["d004-mcp-v1", task_id, attempt, manifest_sha256, source_commit_sha])


def observation(binding, receipts):
    scope = attempt_scope(*(binding[field] for field in
                            ("task_id", "attempt", "manifest_sha256", "source_commit_sha")))
    calls = []
    for item in receipts:
        if (not isinstance(item, dict) or set(item) != RECEIPT_FIELDS
                or item["schema_version"] != "1" or item["scope"] != scope
                or not isinstance(item["call"], dict)):
            raise OSError("D004 tool receipt does not match the attempt")
        calls.append(item["call"])
    return {"schema_version": "1", "binding": dict(binding), "calls": calls} if calls else None
