"""Fail-closed typed plan execution runner (R4)."""
from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from factory_core.typed_plan import is_primitive_type, validate_typed_plan


class PlanExecutionError(ValueError):
    """Fail-closed plan execution error carrying reason_code and completed steps."""

    def __init__(self, reason_code: str, message: str, *, completed_steps: list[str] | None = None):
        super().__init__(f"{reason_code}: {message}")
        self.reason_code = reason_code
        self.completed_steps = list(completed_steps or ())


def execute_typed_plan(
    plan: object,
    *,
    task_id: str,
    attempt: int,
    allowed_capabilities: list[str] | set[str] | frozenset[str],
    capability_specs: dict[str, dict],
    invoke: Callable[[str, dict[str, Any]], Any],
    check_active: Callable[[], object] | None = None,
    screener: Callable[[dict], dict] | None = None,
    max_budget: int = 20,
) -> dict[str, Any]:
    """Validate, screen, and execute a typed plan strictly fail-closed.

    If ``check_active`` is supplied, it is invoked before every step; raising an
    exception or returning ``False`` aborts execution with ``ATTEMPT_INACTIVE``.
    """
    try:
        validated = validate_typed_plan(
            plan,
            task_id=task_id,
            attempt=attempt,
            allowed_capabilities=allowed_capabilities,
            capability_specs=capability_specs,
            max_budget=max_budget,
        )
    except ValueError as exc:
        raise PlanExecutionError("PREFLIGHT_REJECTED", str(exc)) from exc

    if screener is not None:
        try:
            screen = screener(copy.deepcopy(validated))
        except Exception as exc:
            raise PlanExecutionError("SCREENER_UNAVAILABLE", str(exc)) from exc
        if (not isinstance(screen, dict)
                or screen.get("verdict") != "approved"
                or screen.get("flags") != []):
            raise PlanExecutionError("SCREENER_BLOCKED", "plan screening did not pass fail-closed gate")

    steps_by_id = {step["step_id"]: step for step in validated["steps"]}
    outputs: dict[str, Any] = {}
    completed: list[str] = []
    receipts: list[dict[str, Any]] = []

    for step_id in validated["execution_order"]:
        if check_active is not None:
            try:
                active = check_active()
            except Exception as exc:
                raise PlanExecutionError(
                    "ATTEMPT_INACTIVE", str(exc), completed_steps=completed,
                ) from exc
            if active is False:
                raise PlanExecutionError(
                    "ATTEMPT_INACTIVE", "check_active returned False", completed_steps=completed,
                )
        step = steps_by_id[step_id]
        resolved_inputs: dict[str, Any] = {}
        for pname, raw_val in step["inputs"].items():
            if isinstance(raw_val, dict) and "$from" in raw_val:
                resolved_inputs[pname] = outputs[raw_val["$from"]]
            else:
                resolved_inputs[pname] = raw_val
        try:
            out = invoke(step["capability"], resolved_inputs)
        except Exception as exc:
            raise PlanExecutionError(
                "STEP_EXECUTION_FAILED",
                f"step {step_id} failed: {exc}",
                completed_steps=completed,
            ) from exc
        if not is_primitive_type(out, step["output_type"]):
            raise PlanExecutionError(
                "OUTPUT_TYPE_MISMATCH",
                f"step {step_id} returned invalid {step['output_type']}",
                completed_steps=completed,
            )
        outputs[step_id] = out
        completed.append(step_id)
        receipts.append({"step_id": step_id, "capability": step["capability"], "output_type": step["output_type"]})

    return {
        "task_id": task_id,
        "attempt": attempt,
        "execution_order": list(validated["execution_order"]),
        "completed_steps": completed,
        "outputs": outputs,
        "receipts": receipts,
    }
