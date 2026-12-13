"""Validate deterministic semantic contracts and checker verdicts."""
from __future__ import annotations

import re

from factory_core.task import PROJECT_ID, TASK_ID

CONTRACT_FIELDS = frozenset({"checker_id", "checker_version", "inputs"})
VERDICT_FIELDS = frozenset({
    "schema_version",
    "checker_id",
    "checker_version",
    "project_id",
    "task_id",
    "attempt",
    "candidate_commit",
    "result_sha256",
    "verdict",
    "details",
})
_CHECKER_ID = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")
_CHECKER_VERSION = re.compile(r"^[0-9]{1,6}$")
_INPUT_KEY = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_VERDICTS = frozenset({"match", "mismatch", "unavailable"})
APPROVED_DETERMINISTIC_CHECKERS = frozenset({"synthetic.line_count", "m6eda.named_connectivity"})


def validate_semantic_contract(contract: object) -> dict:
    """Validate a declarative semantic_contract attached to a task payload."""
    if not isinstance(contract, dict) or set(contract) != CONTRACT_FIELDS:
        raise ValueError("invalid semantic contract fields")
    checker_id = contract["checker_id"]
    checker_version = contract["checker_version"]
    if not isinstance(checker_id, str) or not _CHECKER_ID.fullmatch(checker_id):
        raise ValueError("invalid semantic checker_id")
    if not isinstance(checker_version, str) or not _CHECKER_VERSION.fullmatch(checker_version):
        raise ValueError("invalid semantic checker_version")
    inputs = contract["inputs"]
    if not isinstance(inputs, dict) or len(inputs) > 20:
        raise ValueError("invalid semantic contract inputs")
    for key, value in inputs.items():
        if not isinstance(key, str) or not _INPUT_KEY.fullmatch(key):
            raise ValueError("invalid semantic contract input key")
        if not isinstance(value, str) or len(value) > 200:
            raise ValueError("invalid semantic contract input value")
    return contract


def validate_semantic_verdict(verdict_obj: object, *, contract: dict, project_id: str,
                              task_id: str, attempt: int, candidate_commit: str,
                              result_sha256: str) -> dict:
    """Validate a deterministic semantic checker verdict against task and result bindings."""
    if not isinstance(verdict_obj, dict) or set(verdict_obj) != VERDICT_FIELDS:
        raise ValueError("invalid semantic verdict fields")
    if verdict_obj["schema_version"] != "1":
        raise ValueError("unsupported semantic verdict schema_version")
    if verdict_obj["checker_id"] != contract["checker_id"]:
        raise ValueError("semantic verdict checker_id mismatch")
    if verdict_obj["checker_version"] != contract["checker_version"]:
        raise ValueError("semantic verdict checker_version mismatch")
    if (not isinstance(project_id, str) or not PROJECT_ID.fullmatch(project_id)
            or verdict_obj["project_id"] != project_id):
        raise ValueError("semantic verdict project_id mismatch")
    if (not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id)
            or verdict_obj["task_id"] != task_id):
        raise ValueError("semantic verdict task_id mismatch")
    if type(verdict_obj["attempt"]) is not int or verdict_obj["attempt"] != attempt:
        raise ValueError("semantic verdict attempt mismatch")
    if (not isinstance(candidate_commit, str) or not _COMMIT.fullmatch(candidate_commit)
            or verdict_obj["candidate_commit"] != candidate_commit):
        raise ValueError("semantic verdict candidate_commit mismatch")
    if (not isinstance(result_sha256, str) or not _SHA256.fullmatch(result_sha256)
            or verdict_obj["result_sha256"] != result_sha256):
        raise ValueError("semantic verdict result_sha256 mismatch")
    if not isinstance(verdict_obj["verdict"], str) or verdict_obj["verdict"] not in _VERDICTS:
        raise ValueError("invalid semantic verdict value")
    details = verdict_obj["details"]
    if not isinstance(details, list) or len(details) > 50:
        raise ValueError("invalid semantic verdict details")
    for item in details:
        if not isinstance(item, str) or not item.strip() or len(item) > 500:
            raise ValueError("invalid semantic verdict detail entry")
    return verdict_obj


def semantic_passed(verdict_obj: dict) -> bool:
    """Return True only when the semantic verdict is an explicit match."""
    return verdict_obj["verdict"] == "match"
