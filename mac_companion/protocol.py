"""Strict task manifest validation. Manifests select operations, never shell commands."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

SCHEMA_VERSION = "1"
TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,79}$")
IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,79}$")
SHA = re.compile(r"^[0-9a-f]{40}$")


class TaskError(ValueError):
    pass


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise TaskError("duplicate JSON key")
        result[key] = value
    return result


def parse_task(raw: bytes, *, now: datetime | None = None) -> tuple[dict, str]:
    if not isinstance(raw, bytes) or not raw or len(raw) > 16_384:
        raise TaskError("task size invalid")
    digest = hashlib.sha256(raw).hexdigest()
    try:
        task = json.loads(raw, object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TaskError("invalid JSON") from exc
    if not isinstance(task, dict):
        raise TaskError("task must be an object")
    required = {"schema_version", "task_id", "operation", "parameters",
                "requested_by_commit", "mode", "expires_at"}
    if set(task) != required:
        raise TaskError("unexpected or missing task fields")
    if task["schema_version"] != SCHEMA_VERSION:
        raise TaskError("unsupported schema_version")
    if not isinstance(task["task_id"], str) or not TASK_ID.fullmatch(task["task_id"]):
        raise TaskError("invalid task_id")
    if not isinstance(task["requested_by_commit"], str) or not SHA.fullmatch(task["requested_by_commit"]):
        raise TaskError("invalid requested_by_commit")
    if task["mode"] != "read_only":
        raise TaskError("only read_only tasks are accepted")
    if not isinstance(task["expires_at"], str):
        raise TaskError("expires_at must be ISO-8601")
    try:
        expiry = datetime.fromisoformat(task["expires_at"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise TaskError("invalid expires_at") from exc
    if expiry.tzinfo is None:
        raise TaskError("expires_at must include timezone")
    current = now or datetime.now(timezone.utc)
    if expiry <= current:
        raise TaskError("task expired")
    if not isinstance(task["parameters"], dict):
        raise TaskError("parameters must be an object")
    validate_operation(task["operation"], task["parameters"])
    return task, digest


def validate_operation(operation: object, params: dict) -> None:
    if not isinstance(operation, str):
        raise TaskError("operation must be a string")
    if operation in {"eda.version", "eda.doctor", "eda.invoke_help", "eda.functions_help"}:
        if params:
            raise TaskError("operation accepts no parameters")
    elif operation == "eda.doc_api":
        if set(params) - {"class_name", "method_name"} or "class_name" not in params:
            raise TaskError("invalid doc_api parameters")
        if not isinstance(params["class_name"], str) or not IDENTIFIER.fullmatch(params["class_name"]):
            raise TaskError("invalid class_name")
        method = params.get("method_name")
        if method is not None and (not isinstance(method, str) or not IDENTIFIER.fullmatch(method)):
            raise TaskError("invalid method_name")
    else:
        raise TaskError("operation not allowlisted")
