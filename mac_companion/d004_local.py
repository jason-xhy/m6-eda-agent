"""D004 v1 composition for a trusted local operator and a private A ledger.

The caller supplies an already approved task and the source commit from trusted
local context. This module is a Python entry point, with no remote listener.
"""
import time

from d004_contract.receipt_scope import attempt_scope, digest
from d004_contract.task import OPERATIONS, SHA, execution_limits, task_timestamp
from factory_core.result import ResultBinding, verify_result_body
from mac_companion.d004_execution import ExecutionGuard
from mac_companion.d004_owner import D004AttemptOwner, LOCAL_BACKEND
from mac_companion.d004_receipts import checked_path
from mac_companion.d004_result_store import body_path, save_body
from mac_companion.protocol import validate_operation
from mac_companion.supervisor import claim_next, create_task, evaluate_task, get_task
from mac_companion.tools import companion_health, run_readonly_operation


def register_local_task(tasks, approval, *, project_id, source_commit_sha, now=None,
                        require_actual_tool_result=False):
    """Persist an approved v1 single-tool task and return the Supervisor pin."""
    if type(approval) is not dict or set(approval) != {
        "schema_version", "task_id", "tool", "parameters", "expires_at",
        "max_tool_calls", "max_runtime_minutes",
    } or approval["schema_version"] != "1":
        raise ValueError("invalid local D004 approval")
    if not isinstance(source_commit_sha, str) or not SHA.fullmatch(source_commit_sha):
        raise ValueError("invalid local D004 source commit")
    approval = dict(approval)
    tool, parameters = approval["tool"], approval["parameters"]
    if not isinstance(tool, str) or tool not in OPERATIONS or type(parameters) is not dict:
        raise ValueError("invalid local D004 approved call")
    approval["parameters"] = parameters = dict(parameters)
    validate_operation(OPERATIONS[tool], parameters)
    now = time.time() if now is None else now
    if task_timestamp(approval["expires_at"], "expires_at").timestamp() <= now:
        raise ValueError("local D004 approval expired")

    payload = {
        "session_backend": LOCAL_BACKEND, "mode": "read_only", "allowed_tools": [tool],
        "approved_call": {"tool": tool, "parameters_sha256": digest(parameters)},
        "manifest_sha256": digest(approval), "source_commit_sha": source_commit_sha,
        "expires_at": approval["expires_at"],
        "max_tool_calls": approval["max_tool_calls"],
        "max_runtime_minutes": approval["max_runtime_minutes"],
    }
    if require_actual_tool_result:
        payload["require_actual_tool_result"] = True
    execution_limits(payload)
    return create_task(
        checked_path(tasks), task_id=approval["task_id"], project_id=project_id,
        kind="engineering", title="Run an approved local D004 query", objective=tool,
        acceptance_criteria=["Record the A receipt and result digest"],
        constraints={"mode": "read_only", "session_backend": LOCAL_BACKEND},
        payload=payload, required_capabilities=[tool], max_attempts=1,
        actor_id="d004-local", now=now,
    )


def claim_local_task(tasks, *, task_id, payload_sha256, workspace_id, clock=time.time):
    """Claim the registered task at attempt one and return its A owner and scope."""
    tasks = checked_path(tasks)
    task = get_task(tasks, task_id, include_payload=True, read_only=True)
    if (task is None or task["payload"].get("session_backend") != LOCAL_BACKEND
            or task["payload_sha256"] != payload_sha256):
        raise ValueError("local D004 task pin does not match")
    payload = task["payload"]
    now = clock()
    if task_timestamp(payload["expires_at"], "expires_at").timestamp() <= now:
        raise ValueError("local D004 approval expired")
    claimed = claim_next(
        tasks, builder_id="d004-local", workspace_id=workspace_id, now=now,
        lease_seconds=payload["max_runtime_minutes"] * 60, target_task_id=task_id,
        expected_payload_sha256=payload_sha256, expected_attempt_count=0,
    )
    if claimed is None:
        raise ValueError("local D004 task is not ready for its first claim")
    attempt = claimed["attempt_count"]
    scope = attempt_scope(task_id, attempt, payload["manifest_sha256"], payload["source_commit_sha"])
    return D004AttemptOwner(tasks, task_id, attempt, clock=clock, backend=LOCAL_BACKEND), scope


def invoke_local(owner, scope, tool, parameters, *, result_store=None):
    """Execute only the registered read via A; the same argument copy reaches the CLI."""
    if owner.backend != LOCAL_BACKEND or type(parameters) is not dict:
        raise ValueError("local D004 execution requires a local owner and parameter object")
    parameters = dict(parameters)

    def run():
        if tool == "companion.health":
            return companion_health()
        return run_readonly_operation(OPERATIONS[tool], parameters)

    if result_store is not None:
        checked_path(result_store / ".store-check")
    response = ExecutionGuard(owner).invoke(scope, tool, parameters, run)
    if result_store is not None:
        receipt = response["d004_receipt"]
        path = body_path(result_store, scope, receipt["call"]["call_id_sha256"])
        save_body(path, {key: value for key, value in response.items() if key != "d004_receipt"})
    return response


def read_local_result(tasks, result_store, *, binding: ResultBinding):
    """Cold-read one sealed local result backed by a native receipt."""
    owner = D004AttemptOwner(tasks, binding.task_id, binding.attempt, backend=LOCAL_BACKEND)
    task = get_task(owner.tasks, binding.task_id, include_payload=True, read_only=True)
    if task is None or task["attempt_count"] != binding.attempt:
        raise ValueError("local D004 result attempt is unavailable")
    payload = task["payload"]
    actual = ResultBinding(task["project_id"], task["task_id"], task["attempt_count"],
                           payload["source_commit_sha"])
    if binding != actual:
        raise ValueError("local D004 result task binding mismatch")
    scope = attempt_scope(actual.task_id, actual.attempt, payload["manifest_sha256"],
                          actual.candidate)
    rows = owner.snapshot(scope)
    if rows is None or len(rows) != 1:
        raise ValueError("one sealed local D004 receipt is required")
    (receipt, expected_sha256), = rows
    if receipt["scope"] != scope or expected_sha256 is None:
        raise ValueError("local D004 receipt has no bound result")
    path = body_path(result_store, scope, receipt["call"]["call_id_sha256"])
    return verify_result_body(binding, actual, path.read_bytes(), expected_sha256)


def evaluate_local_task(tasks, result_store, *, task_id, evaluator_id,
                        evaluator_workspace_id, verdict, evidence, now=None):
    """Compose Supervisor evaluation with the operator's sealed local result store."""
    return evaluate_task(
        tasks, task_id=task_id, evaluator_id=evaluator_id,
        evaluator_workspace_id=evaluator_workspace_id, verdict=verdict, evidence=evidence,
        now=now, trusted_result_reader=lambda binding: read_local_result(tasks, result_store, binding=binding),
    )
