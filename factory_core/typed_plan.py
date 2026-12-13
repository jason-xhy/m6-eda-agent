"""Fail-closed typed task plan validation and deterministic topological ordering (R4)."""
from __future__ import annotations

import re
from collections import deque

from factory_core.task import TASK_ID

PRIMITIVE_TYPES = frozenset({"string", "integer", "boolean"})
MODES = frozenset({"read_only", "bounded_write"})
SIDE_EFFECTS = frozenset({"none", "bounded_write"})
RISK_ORDER = {"low": 0, "medium": 1, "high": 2}
PLAN_FIELDS = frozenset({
    "schema_version",
    "task_id",
    "attempt",
    "mode",
    "max_risk_tier",
    "max_tool_calls",
    "fail_closed",
    "steps",
})
STEP_FIELDS = frozenset({"step_id", "capability", "inputs", "output_type", "after"})
_STEP_ID = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")
_PARAM_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_CAPABILITY_SPEC_FIELDS = frozenset({"params", "output_type", "side_effect", "risk_tier"})


def is_primitive_type(value: object, expected: str) -> bool:
    """Strict primitive type check: bool is never accepted as integer."""
    if expected == "integer":
        return type(value) is int
    if expected == "boolean":
        return type(value) is bool
    if expected == "string":
        return isinstance(value, str)
    return False


def validate_capability_specs(specs: object) -> dict[str, dict]:
    """Validate external capability specifications used for typed plan preflight."""
    if not isinstance(specs, dict) or not 1 <= len(specs) <= 100:
        raise ValueError("invalid capability_specs")
    validated: dict[str, dict] = {}
    for cap_id, spec in specs.items():
        if not isinstance(cap_id, str) or not cap_id or len(cap_id) > 64:
            raise ValueError("invalid capability identifier in specs")
        if not isinstance(spec, dict) or set(spec) != _CAPABILITY_SPEC_FIELDS:
            raise ValueError(f"invalid capability spec fields for {cap_id}")
        params = spec["params"]
        if not isinstance(params, dict) or len(params) > 30:
            raise ValueError(f"invalid capability params for {cap_id}")
        for pname, ptype in params.items():
            if (not isinstance(pname, str) or not _PARAM_NAME.fullmatch(pname)
                    or not isinstance(ptype, str) or ptype not in PRIMITIVE_TYPES):
                raise ValueError(f"invalid param spec {pname!r} for {cap_id}")
        if not isinstance(spec["output_type"], str) or spec["output_type"] not in PRIMITIVE_TYPES:
            raise ValueError(f"invalid output_type for {cap_id}")
        if not isinstance(spec["side_effect"], str) or spec["side_effect"] not in SIDE_EFFECTS:
            raise ValueError(f"invalid side_effect for {cap_id}")
        if not isinstance(spec["risk_tier"], str) or spec["risk_tier"] not in RISK_ORDER:
            raise ValueError(f"invalid risk_tier for {cap_id}")
        validated[cap_id] = spec
    return validated


def validate_typed_plan(
    plan: object,
    *,
    task_id: str,
    attempt: int,
    allowed_capabilities: list[str] | set[str] | frozenset[str],
    capability_specs: dict[str, dict],
    max_budget: int = 20,
) -> dict:
    """Validate a declarative typed task plan and compute a deterministic DAG order."""
    if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
        raise ValueError("invalid task_id")
    if type(attempt) is not int or attempt < 1:
        raise ValueError("invalid attempt")
    if type(max_budget) is not int or not 1 <= max_budget <= 100:
        raise ValueError("invalid max_budget")
    if not isinstance(allowed_capabilities, (list, set, frozenset)) or any(not isinstance(c, str) for c in allowed_capabilities):
        raise ValueError("invalid allowed_capabilities")
    allowed = frozenset(allowed_capabilities)
    specs = validate_capability_specs(capability_specs)

    if not isinstance(plan, dict) or set(plan) != PLAN_FIELDS:
        raise ValueError("invalid typed plan fields")
    if plan["schema_version"] != "1":
        raise ValueError("unsupported typed plan schema_version")
    if plan["task_id"] != task_id:
        raise ValueError("typed plan task_id mismatch")
    if type(plan["attempt"]) is not int or plan["attempt"] != attempt:
        raise ValueError("typed plan attempt mismatch")
    mode = plan["mode"]
    if not isinstance(mode, str) or mode not in MODES:
        raise ValueError("unsupported typed plan mode")
    max_risk_tier = plan["max_risk_tier"]
    if not isinstance(max_risk_tier, str) or max_risk_tier not in RISK_ORDER:
        raise ValueError("invalid typed plan max_risk_tier")
    if plan["fail_closed"] is not True:
        raise ValueError("typed plan must declare fail_closed=True")
    max_calls = plan["max_tool_calls"]
    if type(max_calls) is not int or not 1 <= max_calls <= max_budget:
        raise ValueError("typed plan max_tool_calls out of budget")
    steps = plan["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= max_calls:
        raise ValueError("typed plan steps count out of bounds")

    step_map: dict[str, dict] = {}
    declared_order: list[str] = []
    for step in steps:
        if not isinstance(step, dict) or set(step) != STEP_FIELDS:
            raise ValueError("invalid typed step fields")
        step_id = step["step_id"]
        if not isinstance(step_id, str) or not _STEP_ID.fullmatch(step_id) or step_id in step_map:
            raise ValueError("invalid or duplicate step_id")
        cap = step["capability"]
        if not isinstance(cap, str) or cap not in allowed or cap not in specs:
            raise ValueError(f"capability not allowed or unknown: {cap!r}")
        spec = specs[cap]
        if mode == "read_only" and spec["side_effect"] != "none":
            raise ValueError(f"write capability {cap!r} forbidden in read_only mode")
        if RISK_ORDER[spec["risk_tier"]] > RISK_ORDER[max_risk_tier]:
            raise ValueError(f"capability {cap!r} exceeds max_risk_tier")
        if step["output_type"] != spec["output_type"]:
            raise ValueError(f"step {step_id} output_type mismatch")
        after = step["after"]
        if not isinstance(after, list) or any(not isinstance(dep, str) or dep == step_id for dep in after):
            raise ValueError(f"invalid dependency reference on step {step_id}")
        if len(set(after)) != len(after):
            raise ValueError(f"invalid after dependencies on step {step_id}")
        step_map[step_id] = step
        declared_order.append(step_id)

    for step_id in declared_order:
        step = step_map[step_id]
        after_set = set(step["after"])
        for dep in step["after"]:
            if dep not in step_map:
                raise ValueError(f"unknown dependency {dep!r} on step {step_id}")
        inputs = step["inputs"]
        expected_params = specs[step["capability"]]["params"]
        if not isinstance(inputs, dict) or set(inputs) != set(expected_params):
            raise ValueError(f"step {step_id} inputs do not match capability params")
        for param_name, param_type in expected_params.items():
            val = inputs[param_name]
            if isinstance(val, dict) and set(val) == {"$from"}:
                upstream_id = val["$from"]
                if not isinstance(upstream_id, str) or upstream_id not in after_set:
                    raise ValueError(f"step {step_id} $from {upstream_id!r} missing from after")
                if step_map[upstream_id]["output_type"] != param_type:
                    raise ValueError(f"step {step_id} $from {upstream_id!r} output_type mismatch")
            elif not is_primitive_type(val, param_type):
                raise ValueError(f"step {step_id} parameter {param_name!r} type mismatch")

    # Kahn topological sort preserving declared order for deterministic tie-breaking
    indegree = {sid: len(step_map[sid]["after"]) for sid in declared_order}
    dependents: dict[str, list[str]] = {sid: [] for sid in declared_order}
    for sid in declared_order:
        for dep in step_map[sid]["after"]:
            dependents[dep].append(sid)
    queue = deque(sid for sid in declared_order if indegree[sid] == 0)
    execution_order: list[str] = []
    while queue:
        current = queue.popleft()
        execution_order.append(current)
        for child in dependents[current]:
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)
    if len(execution_order) != len(declared_order):
        raise ValueError("typed plan dependency cycle detected")

    copied_steps = [
        {
            **st,
            "inputs": {k: dict(v) if isinstance(v, dict) else v for k, v in st["inputs"].items()},
            "after": list(st["after"]),
        }
        for st in steps
    ]
    return {**plan, "steps": copied_steps, "execution_order": execution_order}
