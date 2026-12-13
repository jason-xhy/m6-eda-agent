"""D004 task intake schema. Authenticity must be verified before parsing."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from d004_contract.task import ALLOWED_TOOLS as ALLOWED_TOOLS
from d004_contract.task import SHA, TASK_ID, OrchestratorTaskError, execution_limits, task_timestamp

SCHEMA_VERSION = "1"
DEFAULT_REPOSITORY = "jason-xhy/m6-eda-agent"
REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$")
ALLOWED_BACKENDS = {"chatgpt_ui"}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise OrchestratorTaskError("duplicate JSON key")
        result[key] = value
    return result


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
