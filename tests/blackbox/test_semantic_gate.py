"""Blackbox end-to-end test for deterministic semantic gate on F003 acceptance."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mac_companion import supervisor as s
from mac_companion import synthetic_lines
from mac_companion.ci_evidence import Policy
from mac_companion.semantic_checkers import (
    SYNTHETIC_LINE_COUNT,
    SYNTHETIC_LINE_COUNT_VERSION,
    line_count_checker,
)
from tests.governance_fixture import arch_report, attest, pin_policy
from tests.test_mac_companion_iteration_gate import reports


class SemanticGateBlackboxTests(unittest.TestCase):
    def test_both_actions_and_off_by_one_rejection(self):
        raw_input = b"line one\nline two\n\nline three"
        input_sha = hashlib.sha256(raw_input).hexdigest()

        for action in (synthetic_lines.NONEMPTY, synthetic_lines.LF_TERMINATED):
            with self.subTest(action=action), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                db = root / "supervisor.sqlite3"
                input_file = root / "input.txt"
                input_file.write_bytes(raw_input)

                priv = pin_policy(db, "demo", evaluator_id="evaluator-a")
                s.configure_ci_policy(db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))
                s.configure_semantic_checkers(
                    db, project_id="demo", checkers={SYNTHETIC_LINE_COUNT: SYNTHETIC_LINE_COUNT_VERSION},
                )
                s.create_task(
                    db, task_id="COUNT-1", project_id="demo", kind="engineering",
                    title="line count", objective="count lines", acceptance_criteria=["exact match"],
                    payload={
                        "semantic_contract": {
                            "checker_id": SYNTHETIC_LINE_COUNT,
                            "checker_version": SYNTHETIC_LINE_COUNT_VERSION,
                            "inputs": {"input_sha256": input_sha, "action": action},
                        }
                    },
                    now=100,
                )
                s.claim_next(db, builder_id="builder-a", workspace_id="wt-b", now=101)

                expected = synthetic_lines.expected_result(raw_input, action)
                off_by_one_count = json.loads(expected.decode("utf-8"))["count"] + 1
                bad_body = (json.dumps({"count": off_by_one_count}, separators=(",", ":")) + "\n").encode("utf-8")

                # First test off-by-one body with valid schema/binding/digest -> rejected
                bad_ref = {
                    "project_id": "demo", "task_id": "COUNT-1", "attempt": 1,
                    "candidate": "a" * 40, "result_sha256": hashlib.sha256(bad_body).hexdigest(),
                }
                bev = dict(reports(), actual_tool_result=bad_ref)
                bev["architecture_review"] = arch_report("builder", "builder-a", "wt-b", "COUNT-1", 1, "a" * 40)
                s.submit_for_evaluation(db, task_id="COUNT-1", builder_id="builder-a", evidence=bev, now=102)
                for rid, role in ((1, "builder"), (2, "evaluator")):
                    with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval")):
                        s.verify_iteration_ci(db, task_id="COUNT-1", attempt=1, role=role, run_id=rid, now=103)

                eev = dict(reports(role="eval"), actual_tool_result=bad_ref)
                eev["architecture_review"] = arch_report("evaluator", "evaluator-a", "wt-e", "COUNT-1", 1, "a" * 40)
                att = attest(
                    priv, "eval-key-1", project_id="demo", task_id="COUNT-1", attempt=1,
                    candidate_commit="a" * 40, evaluator_id="evaluator-a",
                    evaluator_workspace_id="wt-e", verdict="passed", evidence=eev,
                )
                checker = line_count_checker(lambda _: input_file.read_bytes())
                with self.assertRaisesRegex(s.SupervisorError, "semantic mismatch"):
                    s.evaluate_task(
                        db, task_id="COUNT-1", evaluator_id="evaluator-a",
                        evaluator_workspace_id="wt-e", verdict="passed", evidence=eev, now=104,
                        trusted_result_reader=lambda _: bad_body, attestation=att,
                        semantic_checkers={SYNTHETIC_LINE_COUNT: checker},
                    )
                self.assertEqual(s.get_task(db, "COUNT-1")["status"], "awaiting_evaluation")

                # Now test exact expected body on a fresh task -> completed
                s.create_task(
                    db, task_id="COUNT-2", project_id="demo", kind="engineering",
                    title="line count", objective="count lines", acceptance_criteria=["exact match"],
                    payload={
                        "semantic_contract": {
                            "checker_id": SYNTHETIC_LINE_COUNT,
                            "checker_version": SYNTHETIC_LINE_COUNT_VERSION,
                            "inputs": {"input_sha256": input_sha, "action": action},
                        }
                    },
                    now=105,
                )
                s.claim_next(db, builder_id="builder-a", workspace_id="wt-b", now=106)
                good_ref = {
                    "project_id": "demo", "task_id": "COUNT-2", "attempt": 1,
                    "candidate": "a" * 40, "result_sha256": hashlib.sha256(expected).hexdigest(),
                }
                bev2 = dict(reports(), actual_tool_result=good_ref)
                bev2["architecture_review"] = arch_report("builder", "builder-a", "wt-b", "COUNT-2", 1, "a" * 40)
                s.submit_for_evaluation(db, task_id="COUNT-2", builder_id="builder-a", evidence=bev2, now=107)
                for rid, role in ((3, "builder"), (4, "evaluator")):
                    with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval")):
                        s.verify_iteration_ci(db, task_id="COUNT-2", attempt=1, role=role, run_id=rid, now=108)
                eev2 = dict(reports(role="eval"), actual_tool_result=good_ref)
                eev2["architecture_review"] = arch_report("evaluator", "evaluator-a", "wt-e", "COUNT-2", 1, "a" * 40)
                att2 = attest(
                    priv, "eval-key-1", project_id="demo", task_id="COUNT-2", attempt=1,
                    candidate_commit="a" * 40, evaluator_id="evaluator-a",
                    evaluator_workspace_id="wt-e", verdict="passed", evidence=eev2,
                )
                done = s.evaluate_task(
                    db, task_id="COUNT-2", evaluator_id="evaluator-a",
                    evaluator_workspace_id="wt-e", verdict="passed", evidence=eev2, now=109,
                    trusted_result_reader=lambda _: expected, attestation=att2,
                    semantic_checkers={SYNTHETIC_LINE_COUNT: checker},
                )
                self.assertEqual(done["status"], "completed")
