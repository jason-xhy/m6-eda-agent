"""Bridge validated D004 cloud tasks into the generic F003 supervisor."""
from __future__ import annotations

import re
from pathlib import Path

from mac_companion.supervisor import (
    SupervisorError, create_task, get_task,
)

_SHA = re.compile(r"^[0-9a-f]{40}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")


def import_cloud_task(path: Path, *, task: dict, manifest_sha256: str,
                      source_commit_sha: str, actor_id: str = "daemon-b") -> tuple[dict, bool]:
    """Import an already-authenticated, already-schema-validated D004 task.

    Returns (supervisor_task, created). A repeated identical manifest is a
    no-op; reuse of a task ID with changed content is rejected.
    """
    if not isinstance(task, dict):
        raise SupervisorError("validated cloud task must be an object")
    if not isinstance(manifest_sha256, str) or not _DIGEST.fullmatch(manifest_sha256):
        raise SupervisorError("invalid cloud manifest digest")
    if not isinstance(source_commit_sha, str) or not _SHA.fullmatch(source_commit_sha):
        raise SupervisorError("invalid cloud source commit")
    if task.get("session_backend") != "chatgpt_ui" or task.get("mode") != "read_only":
        raise SupervisorError("only read-only ChatGPT UI tasks can enter the supervisor")
    repository = task.get("repository")
    if not isinstance(repository, str) or repository.count("/") != 1:
        raise SupervisorError("invalid task repository")
    project_id = repository.split("/", 1)[1]
    tools = task.get("allowed_tools")
    if not isinstance(tools, list) or not tools:
        raise SupervisorError("validated task has no allowed tools")

    payload = {
        "repository": repository,
        "branch": task["branch"],
        "session_backend": task["session_backend"],
        "allowed_tools": tools,
        "mode": task["mode"],
        "manifest_sha256": manifest_sha256,
        "source_commit_sha": source_commit_sha,
        "max_runtime_minutes": task["max_runtime_minutes"],
        "max_tool_calls": task["max_tool_calls"],
        "expires_at": task["expires_at"],
    }
    constraints = {
        "mode": "read_only",
        "session_backend": "chatgpt_ui",
        "max_runtime_minutes": task["max_runtime_minutes"],
        "max_tool_calls": task["max_tool_calls"],
    }
    arguments = {
        "task_id": task["task_id"],
        "project_id": project_id,
        "kind": "engineering",
        "title": task["title"],
        "objective": task["objective"],
        "acceptance_criteria": task["acceptance_criteria"],
        "payload": payload,
        "constraints": constraints,
        "required_capabilities": tools,
        "priority": 50,
        "requires_approval": False,
        "max_attempts": 3,
        "actor_id": actor_id,
    }
    try:
        return create_task(path, **arguments), True
    except SupervisorError as exc:
        if "task_id already exists" not in str(exc):
            raise
    existing = get_task(path, task["task_id"], include_payload=True)
    if existing is None:
        raise SupervisorError("task disappeared during idempotent import")
    stored_payload = existing["payload"]
    # Keep polling older immutable intake rows idempotent. Dispatch and the
    # execution guard require saved expiry; old rows do not gain authorization.
    expected_payload = dict(payload)
    if "expires_at" not in stored_payload:
        del expected_payload["expires_at"]
    if (
        existing["project_id"] != project_id
        or existing["kind"] != "engineering"
        or existing["title"] != task["title"]
        or existing["objective"] != task["objective"]
        or existing["acceptance_criteria"] != task["acceptance_criteria"]
        or existing["constraints"] != constraints
        or existing["required_capabilities"] != tools
        or stored_payload != expected_payload
    ):
        raise SupervisorError("task_id reused with a different cloud manifest")
    return existing, False
