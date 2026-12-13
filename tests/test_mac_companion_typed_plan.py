"""Whitebox tests for G7 fail-closed typed task plans and runner."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from factory_core.typed_plan import is_primitive_type, validate_capability_specs, validate_typed_plan
from mac_companion import supervisor as s
from mac_companion.typed_plan_runner import PlanExecutionError, execute_typed_plan

SPECS = {
    "eda.read_net": {
        "params": {"path": "string", "strict": "boolean"},
        "output_type": "string",
        "side_effect": "none",
        "risk_tier": "low",
    },
    "eda.count_pins": {
        "params": {"net": "string", "limit": "integer"},
        "output_type": "integer",
        "side_effect": "none",
        "risk_tier": "medium",
    },
    "eda.write_report": {
        "params": {"count": "integer"},
        "output_type": "boolean",
        "side_effect": "bounded_write",
        "risk_tier": "high",
    },
}


def _plan(**overrides):
    base = {
        "schema_version": "1",
        "task_id": "PLAN-1",
        "attempt": 1,
        "mode": "read_only",
        "max_risk_tier": "medium",
        "max_tool_calls": 4,
        "fail_closed": True,
        "steps": [
            {
                "step_id": "step_count",
                "capability": "eda.count_pins",
                "inputs": {"net": {"$from": "step_read"}, "limit": 10},
                "output_type": "integer",
                "after": ["step_read"],
            },
            {
                "step_id": "step_read",
                "capability": "eda.read_net",
                "inputs": {"path": "board.json", "strict": True},
                "output_type": "string",
                "after": [],
            },
        ],
    }
    base.update(overrides)
    return base


class TypedPlanTests(unittest.TestCase):
    def test_primitive_and_capability_spec_validation(self):
        self.assertTrue(is_primitive_type(3, "integer"))
        self.assertFalse(is_primitive_type(True, "integer"))
        self.assertTrue(is_primitive_type(False, "boolean"))
        self.assertTrue(is_primitive_type("ok", "string"))
        self.assertFalse(is_primitive_type("ok", "unknown"))

        self.assertEqual(set(validate_capability_specs(SPECS)), set(SPECS))
        for bad_specs in (
            {},
            {"": SPECS["eda.read_net"]},
            {"bad": {}},
            {"bad": {**SPECS["eda.read_net"], "params": []}},
            {"bad": {**SPECS["eda.read_net"], "params": {"x": "float"}}},
            {"bad": {**SPECS["eda.read_net"], "output_type": "object"}},
            {"bad": {**SPECS["eda.read_net"], "side_effect": "unbounded"}},
            {"bad": {**SPECS["eda.read_net"], "risk_tier": "critical"}},
        ):
            with self.assertRaises(ValueError):
                validate_capability_specs(bad_specs)

    def test_valid_dag_reorders_steps_deterministically(self):
        validated = validate_typed_plan(
            _plan(),
            task_id="PLAN-1",
            attempt=1,
            allowed_capabilities=["eda.read_net", "eda.count_pins"],
            capability_specs=SPECS,
        )
        self.assertEqual(validated["execution_order"], ["step_read", "step_count"])

    def test_preflight_rejections(self):
        allowed = ["eda.read_net", "eda.count_pins", "eda.write_report"]
        bad_calls = [
            dict(task_id="x", attempt=1, allowed_capabilities=allowed, capability_specs=SPECS),
            dict(task_id="PLAN-1", attempt=0, allowed_capabilities=allowed, capability_specs=SPECS),
            dict(task_id="PLAN-1", attempt=1, allowed_capabilities=allowed, capability_specs=SPECS, max_budget=0),
            dict(task_id="PLAN-1", attempt=1, allowed_capabilities="bad", capability_specs=SPECS),
        ]
        for kw in bad_calls:
            with self.assertRaises(ValueError):
                validate_typed_plan(_plan(), **kw)

        bad_plans = [
            {},
            _plan(schema_version="2"),
            _plan(task_id="OTHER"),
            _plan(attempt=2),
            _plan(mode="arbitrary"),
            _plan(mode=[]),
            _plan(max_risk_tier="critical"),
            _plan(max_risk_tier={}),
            _plan(fail_closed=False),
            _plan(max_tool_calls=25),
            _plan(steps=[]),
            _plan(steps=[{}]),
            _plan(steps=[{**_plan()["steps"][1], "step_id": "BAD"}]),
            _plan(steps=[{**_plan()["steps"][1], "capability": "eda.unknown"}]),
            _plan(steps=[{**_plan()["steps"][1], "output_type": "integer"}]),
            _plan(steps=[{**_plan()["steps"][1], "after": ["step_read"]}]),
            _plan(steps=[{**_plan()["steps"][1], "after": [[]]}]),
            _plan(steps=[{**_plan()["steps"][1], "after": ["missing"]}]),
            _plan(steps=[{**_plan()["steps"][1], "inputs": {}}]),
            _plan(steps=[{**_plan()["steps"][1], "inputs": {"path": 123, "strict": True}}]),
            # bool must be rejected for integer
            _plan(steps=[
                _plan()["steps"][1],
                {**_plan()["steps"][0], "inputs": {"net": {"$from": "step_read"}, "limit": True}},
            ]),
            # $from missing from after
            _plan(steps=[
                _plan()["steps"][1],
                {**_plan()["steps"][0], "after": []},
            ]),
            # $from output_type mismatch
            _plan(steps=[
                _plan()["steps"][1],
                {
                    "step_id": "step_count",
                    "capability": "eda.count_pins",
                    "inputs": {"net": "ok", "limit": {"$from": "step_read"}},
                    "output_type": "integer",
                    "after": ["step_read"],
                },
            ]),
            # write in read_only mode
            _plan(mode="read_only", max_risk_tier="high", steps=[
                {"step_id": "step_w", "capability": "eda.write_report", "inputs": {"count": 1}, "output_type": "boolean", "after": []},
            ]),
            # exceeds max_risk_tier
            _plan(mode="bounded_write", max_risk_tier="low", steps=[
                {"step_id": "step_w", "capability": "eda.write_report", "inputs": {"count": 1}, "output_type": "boolean", "after": []},
            ]),
            # cycle
            _plan(steps=[
                {"step_id": "step_a", "capability": "eda.read_net", "inputs": {"path": "a", "strict": True}, "output_type": "string", "after": ["step_b"]},
                {"step_id": "step_b", "capability": "eda.read_net", "inputs": {"path": "b", "strict": True}, "output_type": "string", "after": ["step_a"]},
            ]),
        ]
        for bad in bad_plans:
            with self.assertRaises(ValueError):
                validate_typed_plan(
                    bad, task_id="PLAN-1", attempt=1,
                    allowed_capabilities=allowed, capability_specs=SPECS,
                )

    def test_runner_screener_fail_closed_and_midplan_revocation_and_faults(self):
        # 1. Preflight rejected
        with self.assertRaises(PlanExecutionError) as ctx:
            execute_typed_plan(
                _plan(fail_closed=False),
                task_id="PLAN-1", attempt=1,
                allowed_capabilities=["eda.read_net", "eda.count_pins"],
                capability_specs=SPECS, invoke=lambda c, i: None,
            )
        self.assertEqual(ctx.exception.reason_code, "PREFLIGHT_REJECTED")

        # 2. Screener fail-closed on exception or flagged/non-empty flags
        for screener_fn, expected_code in (
            (lambda _: (_ for _ in ()).throw(RuntimeError("down")), "SCREENER_UNAVAILABLE"),
            (lambda _: {"verdict": "flagged", "flags": ["suspicious"]}, "SCREENER_BLOCKED"),
            (lambda _: {"verdict": "approved", "flags": ["minor"]}, "SCREENER_BLOCKED"),
        ):
            invoked = []
            with self.assertRaises(PlanExecutionError) as ctx:
                execute_typed_plan(
                    _plan(),
                    task_id="PLAN-1", attempt=1,
                    allowed_capabilities=["eda.read_net", "eda.count_pins"],
                    capability_specs=SPECS,
                    invoke=lambda c, i: invoked.append(c),
                    screener=screener_fn,
                )
            self.assertEqual(ctx.exception.reason_code, expected_code)
            self.assertEqual(invoked, [])

        # 3. Step failure halts without retry
        calls = []

        def fail_second(cap, inputs):
            calls.append((cap, inputs))
            if cap == "eda.read_net":
                return "net-data"
            raise RuntimeError("tool crashed")

        with self.assertRaises(PlanExecutionError) as ctx:
            execute_typed_plan(
                _plan(),
                task_id="PLAN-1", attempt=1,
                allowed_capabilities=["eda.read_net", "eda.count_pins"],
                capability_specs=SPECS,
                invoke=fail_second,
                screener=lambda _: {"verdict": "approved", "flags": []},
            )
        self.assertEqual(ctx.exception.reason_code, "STEP_EXECUTION_FAILED")
        self.assertEqual(ctx.exception.completed_steps, ["step_read"])
        self.assertEqual(len(calls), 2)

        # 4. Output type mismatch halts
        with self.assertRaises(PlanExecutionError) as ctx:
            execute_typed_plan(
                _plan(),
                task_id="PLAN-1", attempt=1,
                allowed_capabilities=["eda.read_net", "eda.count_pins"],
                capability_specs=SPECS,
                invoke=lambda c, i: "net" if c == "eda.read_net" else True,
            )
        self.assertEqual(ctx.exception.reason_code, "OUTPUT_TYPE_MISMATCH")
        self.assertEqual(ctx.exception.completed_steps, ["step_read"])

        # 5. Mid-plan revocation via supervisor.revoke_attempt halts remaining steps
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "state.db"
            s.create_task(
                db, task_id="PLAN-1", project_id="demo", kind="engineering",
                title="plan", objective="run", acceptance_criteria=["ok"], now=100,
            )
            s.claim_next(db, builder_id="builder-a", workspace_id="wt-b", now=101, lease_seconds=300)

            def revoke_during_first(cap, inputs):
                if cap == "eda.read_net":
                    s.revoke_attempt(
                        db, task_id="PLAN-1", expected_attempt=1,
                        reason_code="MIDPLAN_ABORT", actor_id="owner", now=105,
                    )
                    return "net-data"
                raise AssertionError("step_count should never run after revocation")

            with self.assertRaises(PlanExecutionError) as ctx:
                execute_typed_plan(
                    _plan(),
                    task_id="PLAN-1", attempt=1,
                    allowed_capabilities=["eda.read_net", "eda.count_pins"],
                    capability_specs=SPECS,
                    invoke=revoke_during_first,
                    check_active=lambda: s.check_attempt_active(
                        db, task_id="PLAN-1", attempt=1, builder_id="builder-a", workspace_id="wt-b", now=106,
                    ),
                )
            self.assertEqual(ctx.exception.reason_code, "ATTEMPT_INACTIVE")
            self.assertEqual(ctx.exception.completed_steps, ["step_read"])

        # 6. check_active returning False must fail closed
        invoked_after_false = []
        with self.assertRaises(PlanExecutionError) as false_ctx:
            execute_typed_plan(
                _plan(),
                task_id="PLAN-1", attempt=1,
                allowed_capabilities=["eda.read_net", "eda.count_pins"],
                capability_specs=SPECS,
                invoke=lambda c, i: invoked_after_false.append(c) or "ok",
                check_active=lambda: False,
            )
        self.assertEqual(false_ctx.exception.reason_code, "ATTEMPT_INACTIVE")
        self.assertEqual(invoked_after_false, [])

        # 7. Screener mutating validated_plan cannot affect execution
        def mutating_screener(validated_plan: dict) -> dict:
            validated_plan["execution_order"].reverse()
            for st in validated_plan["steps"]:
                st["inputs"]["limit"] = 999
                st["capability"] = "eda.write_report"
            return {"verdict": "approved", "flags": []}

        # 8. Happy path
        seen_inputs = []
        res = execute_typed_plan(
            _plan(),
            task_id="PLAN-1", attempt=1,
            allowed_capabilities=["eda.read_net", "eda.count_pins"],
            capability_specs=SPECS,
            invoke=lambda c, i: (seen_inputs.append((c, dict(i))), "net-data" if c == "eda.read_net" else len(i["net"]))[1],
            screener=mutating_screener,
        )
        self.assertEqual(res["completed_steps"], ["step_read", "step_count"])
        self.assertEqual(seen_inputs[1][1]["limit"], 10)
        self.assertEqual(res["outputs"]["step_count"], 8)
