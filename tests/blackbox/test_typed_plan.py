"""Blackbox end-to-end tests for fail-closed typed task plan execution."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from mac_companion import supervisor as s
from mac_companion.typed_plan_runner import PlanExecutionError, execute_typed_plan

SPECS = {
    "eda.inspect": {
        "params": {"target": "string"},
        "output_type": "string",
        "side_effect": "none",
        "risk_tier": "low",
    },
    "eda.summarize": {
        "params": {"raw": "string", "max_items": "integer"},
        "output_type": "integer",
        "side_effect": "none",
        "risk_tier": "low",
    },
}


class TypedPlanBlackboxTests(unittest.TestCase):
    def test_flagged_plan_rejected_and_midplan_revoke_halts_and_clean_dag_succeeds(self):
        plan = {
            "schema_version": "1",
            "task_id": "TASK-TP-1",
            "attempt": 1,
            "mode": "read_only",
            "max_risk_tier": "low",
            "max_tool_calls": 4,
            "fail_closed": True,
            "steps": [
                {
                    "step_id": "step_sum",
                    "capability": "eda.summarize",
                    "inputs": {"raw": {"$from": "step_ins"}, "max_items": 5},
                    "output_type": "integer",
                    "after": ["step_ins"],
                },
                {
                    "step_id": "step_ins",
                    "capability": "eda.inspect",
                    "inputs": {"target": "netlist.json"},
                    "output_type": "string",
                    "after": [],
                },
            ],
        }

        # Flagged plan must not execute any tool
        executed = []
        with self.assertRaises(PlanExecutionError) as ctx:
            execute_typed_plan(
                plan, task_id="TASK-TP-1", attempt=1,
                allowed_capabilities=["eda.inspect", "eda.summarize"],
                capability_specs=SPECS,
                invoke=lambda c, i: executed.append(c),
                screener=lambda _: {"verdict": "flagged", "flags": ["anomalous_sequence"]},
            )
        self.assertEqual(ctx.exception.reason_code, "SCREENER_BLOCKED")
        self.assertEqual(executed, [])

        # Clean DAG executes in topological order
        res = execute_typed_plan(
            plan, task_id="TASK-TP-1", attempt=1,
            allowed_capabilities=["eda.inspect", "eda.summarize"],
            capability_specs=SPECS,
            invoke=lambda c, i: "U1,U2" if c == "eda.inspect" else len(i["raw"].split(",")),
            screener=lambda _: {"verdict": "approved", "flags": []},
        )
        self.assertEqual(res["execution_order"], ["step_ins", "step_sum"])
        self.assertEqual(res["outputs"]["step_sum"], 2)

        # Mid-plan revocation halts step 2
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "supervisor.sqlite3"
            s.create_task(
                db, task_id="TASK-TP-1", project_id="demo", kind="validation",
                title="Typed Plan", objective="test", acceptance_criteria=["ok"], now=100,
            )
            s.claim_next(db, builder_id="builder-a", workspace_id="wt-b", now=101)

            def step_fn(cap, inputs):
                if cap == "eda.inspect":
                    s.revoke_attempt(
                        db, task_id="TASK-TP-1", expected_attempt=1,
                        reason_code="OPERATOR_STOP", actor_id="owner", now=102,
                    )
                    return "U1,U2"
                raise AssertionError("step_sum must not execute")

            with self.assertRaises(PlanExecutionError) as rev_ctx:
                execute_typed_plan(
                    plan, task_id="TASK-TP-1", attempt=1,
                    allowed_capabilities=["eda.inspect", "eda.summarize"],
                    capability_specs=SPECS,
                    invoke=step_fn,
                    check_active=lambda: s.check_attempt_active(
                        db, task_id="TASK-TP-1", attempt=1,
                        builder_id="builder-a", workspace_id="wt-b", now=103,
                    ),
                )
            self.assertEqual(rev_ctx.exception.reason_code, "ATTEMPT_INACTIVE")
            self.assertEqual(rev_ctx.exception.completed_steps, ["step_ins"])
