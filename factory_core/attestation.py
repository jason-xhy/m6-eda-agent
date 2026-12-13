"""Canonical evaluation attestation statement and signature envelope."""
from __future__ import annotations

import hashlib
import json
import re

from factory_core.task import ACTOR_ID, PROJECT_ID, TASK_ID

SCHEMA = "factory-evaluation-attestation-v1"
_VERDICTS = frozenset({"passed", "changes_requested", "rejected"})
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SIGNATURE_HEX = re.compile(r"^[0-9a-f]{128}$")


def evaluation_statement(*, project_id: str, task_id: str, attempt: int,
                         candidate_commit: str | None, evaluator_id: str,
                         evaluator_workspace_id: str, verdict: str,
                         evidence_sha256: str, rules_sha256: str) -> bytes:
    """Build canonical UTF-8 statement bytes bound to task, candidate, evaluator, verdict, evidence, and rules."""
    if not isinstance(project_id, str) or not PROJECT_ID.fullmatch(project_id):
        raise ValueError("invalid project_id")
    if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
        raise ValueError("invalid task_id")
    if type(attempt) is not int or attempt < 1:
        raise ValueError("invalid attempt")
    if candidate_commit is not None and (not isinstance(candidate_commit, str) or not _COMMIT.fullmatch(candidate_commit)):
        raise ValueError("invalid candidate_commit")
    if not isinstance(evaluator_id, str) or not ACTOR_ID.fullmatch(evaluator_id):
        raise ValueError("invalid evaluator_id")
    if not isinstance(evaluator_workspace_id, str) or not ACTOR_ID.fullmatch(evaluator_workspace_id):
        raise ValueError("invalid evaluator_workspace_id")
    if not isinstance(verdict, str) or verdict not in _VERDICTS:
        raise ValueError("invalid verdict")
    if not isinstance(evidence_sha256, str) or not _SHA256.fullmatch(evidence_sha256):
        raise ValueError("invalid evidence_sha256")
    if not isinstance(rules_sha256, str) or not _SHA256.fullmatch(rules_sha256):
        raise ValueError("invalid rules_sha256")
    payload = {
        "schema": SCHEMA,
        "project_id": project_id,
        "task_id": task_id,
        "attempt": attempt,
        "candidate_commit": candidate_commit,
        "evaluator_id": evaluator_id,
        "evaluator_workspace_id": evaluator_workspace_id,
        "verdict": verdict,
        "evidence_sha256": evidence_sha256,
        "rules_sha256": rules_sha256,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def canonical_json(value: object, *, limit: int, field: str) -> tuple[str, str]:
    """Serialize value as canonical UTF-8 JSON and return (encoded, sha256_hex)."""
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be JSON-compatible data") from exc
    raw = encoded.encode("utf-8")
    if len(raw) > limit:
        raise ValueError(f"{field} exceeds size limit")
    return encoded, hashlib.sha256(raw).hexdigest()


def parse_attestation(att: object) -> tuple[str, bytes]:
    """Validate and decode an attestation envelope into (key_id, raw_signature_bytes)."""
    if not isinstance(att, dict) or set(att) != {"key_id", "signature"}:
        raise ValueError("invalid attestation envelope")
    key_id = att["key_id"]
    signature = att["signature"]
    if not isinstance(key_id, str) or not ACTOR_ID.fullmatch(key_id):
        raise ValueError("invalid attestation key_id")
    if not isinstance(signature, str) or not _SIGNATURE_HEX.fullmatch(signature):
        raise ValueError("invalid attestation signature")
    return key_id, bytes.fromhex(signature)
