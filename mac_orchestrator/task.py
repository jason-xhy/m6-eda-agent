"""D004 task intake schema. Authenticity must be verified before parsing."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

SCHEMA_VERSION = "1"
DEFAULT_REPOSITORY = "jason-xhy/m6-eda-agent"
TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,79}$")
SHA = re.compile(r"^[0-9a-f]{40}$")
REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$")
ALLOWED_BACKENDS = {"chatgpt_ui"}
ALLOWED_TOOLS = {
    "companion.health",
    "companion.eda.doc_api",
}


class OrchestratorTaskError(ValueError):
    pass


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise OrchestratorTaskError("duplicate JSON key")
        result[key] = value
    return result


def task_timestamp(value: object, field: str) -> datetime:
    if not isinstance(value, str):
        raise OrchestratorTaskError(f"{field} must be ISO-8601")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise OrchestratorTaskError(f"invalid {field}") from exc
    if parsed.tzinfo is None:
        raise OrchestratorTaskError(f"{field} must include timezone")
    return parsed


def execution_limits(task: dict) -> tuple[list[str], int, int]:
    """Check the same tool and limit contract at intake and at execution."""
    tools = task.get("allowed_tools")
    if (not isinstance(tools, list) or not tools
            or any(not isinstance(x, str) for x in tools)
            or len(tools) != len(set(tools))
            or not set(tools).issubset(ALLOWED_TOOLS)):
        raise OrchestratorTaskError("requested tools exceed local allowlist")
    runtime = task.get("max_runtime_minutes")
    calls = task.get("max_tool_calls")
    if type(runtime) is not int or not 1 <= runtime <= 120:
        raise OrchestratorTaskError("max_runtime_minutes out of range")
    if type(calls) is not int or not 1 <= calls <= 500:
        raise OrchestratorTaskError("max_tool_calls out of range")
    return tools, calls, runtime


def parse_cloud_task(raw: bytes, *, now: datetime | None = None,
                     expected_repository: str = DEFAULT_REPOSITORY,
                     allowed_branches: tuple[str, ...] = ("main", "eda/h001-readonly-integration")) -> tuple[dict, str]:
    """Validate a declarative task. Caller must authenticate its source commit first."""
    if not isinstance(raw, bytes) or not raw or len(raw) > 32_768:
        raise OrchestratorTaskError("task size invalid")
    digest = hashlib.sha256(raw).hexdigest()
    try:
        task = json.loads(raw, object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OrchestratorTaskError("invalid task JSON") from exc
    if not isinstance(task, dict):
        raise OrchestratorTaskError("task must be an object")

    required = {
        "schema_version", "task_id", "title", "session_backend", "objective",
        "acceptance_criteria", "repository", "branch", "allowed_tools", "mode",
        "max_runtime_minutes", "max_tool_calls", "created_at", "expires_at",
        "requested_by_commit",
    }
    if set(task) != required:
        raise OrchestratorTaskError("unexpected or missing task fields")
    if task["schema_version"] != SCHEMA_VERSION:
        raise OrchestratorTaskError("unsupported task schema")
    if not isinstance(task["task_id"], str) or not TASK_ID.fullmatch(task["task_id"]):
        raise OrchestratorTaskError("invalid task_id")
    if not isinstance(task["requested_by_commit"], str) or not SHA.fullmatch(task["requested_by_commit"]):
        raise OrchestratorTaskError("invalid requested_by_commit")
    if not isinstance(task["session_backend"], str) or task["session_backend"] not in ALLOWED_BACKENDS:
        raise OrchestratorTaskError("only token-free ChatGPT UI session creation is permitted; API backend is disabled")
    if task["repository"] != expected_repository or not REPOSITORY.fullmatch(task["repository"]):
        raise OrchestratorTaskError("repository is not allowlisted")
    branch = task["branch"]
    if (not isinstance(branch, str) or not BRANCH.fullmatch(branch)
            or ".." in branch or branch.startswith("/") or branch.endswith("/")
            or branch not in allowed_branches):
        raise OrchestratorTaskError("branch is not allowlisted")
    if task["mode"] != "read_only":
        raise OrchestratorTaskError("D004 v1 accepts read_only tasks only")
    for field, limit in (("title", 160), ("objective", 4000)):
        value = task[field]
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise OrchestratorTaskError(f"invalid {field}")
    criteria = task["acceptance_criteria"]
    if (not isinstance(criteria, list) or not 1 <= len(criteria) <= 20
            or any(not isinstance(x, str) or not x.strip() or len(x) > 500 for x in criteria)):
        raise OrchestratorTaskError("invalid acceptance_criteria")
    execution_limits(task)
    created = task_timestamp(task["created_at"], "created_at")
    expires = task_timestamp(task["expires_at"], "expires_at")
    current = now or datetime.now(timezone.utc)
    if created > current or expires <= current or expires <= created:
        raise OrchestratorTaskError("task is not currently valid")
    return task, digest
