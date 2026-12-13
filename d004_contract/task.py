"""D004 v1 identifiers, operation mappings and execution limits shared by A and B."""
from __future__ import annotations

import re
from datetime import datetime
from types import MappingProxyType

TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,79}$")
SHA = re.compile(r"^[0-9a-f]{40}$")
OPERATIONS = MappingProxyType({
    "companion.health": "eda.version",
    "companion.eda.doc_api": "eda.doc_api",
})
ALLOWED_TOOLS = frozenset(OPERATIONS)


class OrchestratorTaskError(ValueError):
    pass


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
