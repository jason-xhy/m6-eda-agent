"""Whitebox tests for deterministic semantic contracts and F003 semantic gate."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from factory_core.result import ResultBinding
from factory_core.semantic import (
    semantic_passed,
    validate_semantic_contract,
    validate_semantic_verdict,
)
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


class SemanticContractUnitTests(unittest.TestCase):
    def test_validate_contract_positive_and_negative(self):
        valid = {"checker_id": "synthetic.line_count", "checker_version": "1", "inputs": {"action": "a"}}
        self.assertEqual(validate_semantic_contract(valid), valid)
        for bad in (
            [],
            {"checker_id": "synthetic.line_count", "checker_version": "1"},
            {"checker_id": "BadId", "checker_version": "1", "inputs": {}},
            {"checker_id": "synthetic.line_count", "checker_version": "v1", "inputs": {}},
            {"checker_id": "synthetic.line_count", "checker_version": "1", "inputs": []},
            {"checker_id": "synthetic.line_count", "checker_version": "1", "inputs": {"BAD": "x"}},
            {"checker_id": "synthetic.line_count", "checker_version": "1", "inputs": {"ok": "x" * 201}},
            {"checker_id": "synthetic.line_count", "checker_version": "1",
             "inputs": {f"k{i}": "v" for i in range(21)}},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_semantic_contract(bad)

    def test_validate_verdict_positive_and_negative(self):
        contract = {"checker_id": "synthetic.line_count", "checker_version": "1", "inputs": {}}
        base = {
            "schema_version": "1",
            "checker_id": "synthetic.line_count",
            "checker_version": "1",
            "project_id": "demo",
            "task_id": "SEM-1",
            "attempt": 1,
            "candidate_commit": "a" * 40,
            "result_sha256": "b" * 64,
            "verdict": "match",
            "details": ["ok"],
        }
        self.assertEqual(
            validate_semantic_verdict(
                base, contract=contract, project_id="demo", task_id="SEM-1",
                attempt=1, candidate_commit="a" * 40, result_sha256="b" * 64,
            ),
            base,
        )
        self.assertTrue(semantic_passed(base))
        self.assertFalse(semantic_passed(dict(base, verdict="mismatch")))
        for bad_patch in (
            {"schema_version": "2"},
            {"checker_id": "other"},
            {"checker_version": "2"},
            {"project_id": "other"},
            {"task_id": "SEM-2"},
            {"attempt": 2},
            {"candidate_commit": "c" * 40},
            {"result_sha256": "d" * 64},
            {"verdict": "unknown"},
            {"verdict": ["match"]},
            {"details": "not-a-list"},
            {"details": ["  "]},
            {"details": ["x" * 501]},
        ):
            bad = dict(base, **bad_patch)
            with self.subTest(bad_patch=bad_patch), self.assertRaises(ValueError):
                validate_semantic_verdict(
                    bad, contract=contract, project_id="demo", task_id="SEM-1",
                    attempt=1, candidate_commit="a" * 40, result_sha256="b" * 64,
                )


class SemanticGateSupervisorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "state.db"
        self.raw_input = b"alpha\n\nbeta\n"
        self.input_sha = hashlib.sha256(self.raw_input).hexdigest()
        self.eval_priv = pin_policy(self.db, "demo", evaluator_id="evaluator-a")
        s.configure_ci_policy(self.db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))

    def _setup_task(self, body: bytes, *, contract: dict | None, pin_checker: bool = True,
                    checker_version: str = SYNTHETIC_LINE_COUNT_VERSION):
        if pin_checker:
            s.configure_semantic_checkers(
                self.db, project_id="demo", checkers={SYNTHETIC_LINE_COUNT: checker_version},
            )
        payload = {"semantic_contract": contract} if contract is not None else {}
        s.create_task(
            self.db, task_id="SEM-1", project_id="demo", kind="engineering",
            title="semantic", objective="verify count", acceptance_criteria=["match"],
            payload=payload, now=100,
        )
        s.create_task(
            self.db, task_id="SEM-2", project_id="demo", kind="engineering",
            title="downstream", objective="unlock", acceptance_criteria=["ready"],
            depends_on=["SEM-1"], now=100,
        )
        s.claim_next(self.db, builder_id="builder-a", workspace_id="wt-b", now=101)
        binding = dict(project_id="demo", task_id="SEM-1", attempt=1, candidate="a" * 40)
        ref = dict(binding, result_sha256=hashlib.sha256(body).hexdigest())
        bev = dict(reports(), actual_tool_result=ref)
        bev["architecture_review"] = arch_report("builder", "builder-a", "wt-b", "SEM-1", 1, "a" * 40)
        s.submit_for_evaluation(self.db, task_id="SEM-1", builder_id="builder-a", evidence=bev, now=102)
        for run_id, role in ((11, "builder"), (12, "evaluator")):
            with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval")):
                s.verify_iteration_ci(self.db, task_id="SEM-1", attempt=1, role=role, run_id=run_id, now=103)
        eev = dict(reports(role="eval"), actual_tool_result=ref)
        eev["architecture_review"] = arch_report("evaluator", "evaluator-a", "wt-e", "SEM-1", 1, "a" * 40)
        att = attest(
            self.eval_priv, "eval-key-1", project_id="demo", task_id="SEM-1", attempt=1,
            candidate_commit="a" * 40, evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="passed", evidence=eev,
        )
        return eev, att

    def _default_contract(self):
        return {
            "checker_id": SYNTHETIC_LINE_COUNT,
            "checker_version": SYNTHETIC_LINE_COUNT_VERSION,
            "inputs": {"input_sha256": self.input_sha, "action": synthetic_lines.NONEMPTY},
        }

    def _assert_blocked(self):
        self.assertEqual(s.get_task(self.db, "SEM-1")["status"], "awaiting_evaluation")
        self.assertEqual(s.get_task(self.db, "SEM-2")["status"], "queued")
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM evaluations WHERE task_id='SEM-1'").fetchone()[0], 0)

    def test_configure_semantic_checkers_idempotent_immutable_and_invalid(self):
        s.configure_semantic_checkers(self.db, project_id="demo", checkers={"synthetic.line_count": "1"})
        s.configure_semantic_checkers(self.db, project_id="demo", checkers={"synthetic.line_count": "1"})
        with self.assertRaisesRegex(s.SupervisorError, "already pinned"):
            s.configure_semantic_checkers(self.db, project_id="demo", checkers={"synthetic.line_count": "2"})
        for bad_args in (
            dict(project_id="bad id!", checkers={"synthetic.line_count": "1"}),
            dict(project_id="demo", checkers={}),
            dict(project_id="demo", checkers={"Bad": "1"}),
            dict(project_id="demo", checkers={"llm.judge": "1"}),
        ):
            with self.subTest(bad_args=bad_args), self.assertRaises(s.SupervisorError):
                s.configure_semantic_checkers(self.db, **bad_args)

        # Direct checker version & non-dict inputs checks
        checker = line_count_checker(lambda _: self.raw_input)
        binding = ResultBinding("demo", "SEM-1", 1, "a" * 40)
        self.assertEqual(
            checker(binding, b"{}", {"checker_id": SYNTHETIC_LINE_COUNT, "checker_version": "2", "inputs": {}})["verdict"],
            "unavailable",
        )
        self.assertEqual(
            checker(binding, b"{}", {"checker_id": SYNTHETIC_LINE_COUNT, "checker_version": "1", "inputs": []})["verdict"],
            "unavailable",
        )

    def test_matching_body_completes_and_unlocks_dependent(self):
        good = synthetic_lines.expected_result(self.raw_input, synthetic_lines.NONEMPTY)
        eev, att = self._setup_task(good, contract=self._default_contract())
        checker = line_count_checker(lambda sha: self.raw_input)
        res = s.evaluate_task(
            self.db, task_id="SEM-1", evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="passed", evidence=eev, now=104,
            trusted_result_reader=lambda _: good, attestation=att,
            semantic_checkers={SYNTHETIC_LINE_COUNT: checker},
        )
        self.assertEqual(res["status"], "completed")
        self.assertEqual(s.get_task(self.db, "SEM-2")["status"], "ready")
        ev_details = [e for e in s.task_events(self.db, "SEM-1") if e["event_type"] == "evaluated"][-1]["details"]
        self.assertIn("semantic_verdict_sha256", ev_details)

    def test_wrong_count_with_valid_schema_and_digest_is_rejected(self):
        wrong = (json.dumps({"count": 999}, separators=(",", ":")) + "\n").encode("utf-8")
        eev, att = self._setup_task(wrong, contract=self._default_contract())
        checker = line_count_checker(lambda sha: self.raw_input)
        with self.assertRaisesRegex(s.SupervisorError, "semantic mismatch"):
            s.evaluate_task(
                self.db, task_id="SEM-1", evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-e", verdict="passed", evidence=eev, now=104,
                trusted_result_reader=lambda _: wrong, attestation=att,
                semantic_checkers={SYNTHETIC_LINE_COUNT: checker},
            )
        self._assert_blocked()

    def test_unavailable_and_pin_and_contract_failures_block(self):
        good = synthetic_lines.expected_result(self.raw_input, synthetic_lines.NONEMPTY)

        # Missing from mapping
        eev, att = self._setup_task(good, contract=self._default_contract())
        with self.assertRaisesRegex(s.SupervisorError, "unavailable"):
            s.evaluate_task(
                self.db, task_id="SEM-1", evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-e", verdict="passed", evidence=eev, now=104,
                trusted_result_reader=lambda _: good, attestation=att,
                semantic_checkers={},
            )
        self._assert_blocked()

        # Checker raises
        def boom(binding, body, contract):
            raise RuntimeError("boom")

        with self.assertRaisesRegex(s.SupervisorError, "unavailable"):
            s.evaluate_task(
                self.db, task_id="SEM-1", evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-e", verdict="passed", evidence=eev, now=104,
                trusted_result_reader=lambda _: good, attestation=att,
                semantic_checkers={SYNTHETIC_LINE_COUNT: boom},
            )
        self._assert_blocked()

        # Input digest mismatch inside line_count_checker -> unavailable
        wrong_input_checker = line_count_checker(lambda sha: b"different input")
        with self.assertRaisesRegex(s.SupervisorError, "unavailable"):
            s.evaluate_task(
                self.db, task_id="SEM-1", evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-e", verdict="passed", evidence=eev, now=104,
                trusted_result_reader=lambda _: good, attestation=att,
                semantic_checkers={SYNTHETIC_LINE_COUNT: wrong_input_checker},
            )
        self._assert_blocked()

        # Missing trusted_result_reader
        with self.assertRaisesRegex(s.SupervisorError, "trusted result reader"):
            s.evaluate_task(
                self.db, task_id="SEM-1", evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-e", verdict="passed", evidence=eev, now=104,
                trusted_result_reader=None, attestation=att,
                semantic_checkers={SYNTHETIC_LINE_COUNT: line_count_checker(lambda _: self.raw_input)},
            )
        self._assert_blocked()

        # Checker returns wrong task_id / result_sha256
        def forged_verdict(binding: ResultBinding, body: bytes, contract: dict) -> dict:
            v = line_count_checker(lambda _: self.raw_input)(binding, body, contract)
            v["task_id"] = "OTHER-TASK"
            return v

        with self.assertRaisesRegex(s.SupervisorError, "task_id mismatch"):
            s.evaluate_task(
                self.db, task_id="SEM-1", evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-e", verdict="passed", evidence=eev, now=104,
                trusted_result_reader=lambda _: good, attestation=att,
                semantic_checkers={SYNTHETIC_LINE_COUNT: forged_verdict},
            )
        self._assert_blocked()

    def test_unpinned_or_version_mismatch_or_invalid_contract_or_no_contract(self):
        good = synthetic_lines.expected_result(self.raw_input, synthetic_lines.NONEMPTY)
        # Task without contract unaffected
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "s.db"
            priv = pin_policy(db, "demo", evaluator_id="evaluator-a")
            s.configure_ci_policy(db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))
            s.create_task(db, task_id="PLAIN-1", project_id="demo", kind="engineering",
                          title="plain", objective="o", acceptance_criteria=["c"], now=100)
            s.claim_next(db, builder_id="builder-a", workspace_id="wt-b", now=101)
            bev = reports()
            bev["architecture_review"] = arch_report("builder", "builder-a", "wt-b", "PLAIN-1", 1, "a" * 40)
            s.submit_for_evaluation(db, task_id="PLAIN-1", builder_id="builder-a", evidence=bev, now=102)
            for rid, role in ((1, "builder"), (2, "evaluator")):
                with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval")):
                    s.verify_iteration_ci(db, task_id="PLAIN-1", attempt=1, role=role, run_id=rid, now=103)
            eev = reports(role="eval")
            eev["architecture_review"] = arch_report("evaluator", "evaluator-a", "wt-e", "PLAIN-1", 1, "a" * 40)
            att = attest(priv, "eval-key-1", project_id="demo", task_id="PLAIN-1", attempt=1,
                         candidate_commit="a" * 40, evaluator_id="evaluator-a",
                         evaluator_workspace_id="wt-e", verdict="passed", evidence=eev)
            self.assertEqual(
                s.evaluate_task(db, task_id="PLAIN-1", evaluator_id="evaluator-a",
                                evaluator_workspace_id="wt-e", verdict="passed",
                                evidence=eev, now=104, attestation=att)["status"],
                "completed",
            )

        # Unpinned checker
        with tempfile.TemporaryDirectory() as td:
            self.db = Path(td) / "unpinned.db"
            self.eval_priv = pin_policy(self.db, "demo", evaluator_id="evaluator-a")
            s.configure_ci_policy(self.db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))
            eev, att = self._setup_task(good, contract=self._default_contract(), pin_checker=False)
            with self.assertRaisesRegex(s.SupervisorError, "not pinned"):
                s.evaluate_task(
                    self.db, task_id="SEM-1", evaluator_id="evaluator-a",
                    evaluator_workspace_id="wt-e", verdict="passed", evidence=eev, now=104,
                    trusted_result_reader=lambda _: good, attestation=att,
                    semantic_checkers={SYNTHETIC_LINE_COUNT: line_count_checker(lambda _: self.raw_input)},
                )

        # Version mismatch
        with tempfile.TemporaryDirectory() as td:
            self.db = Path(td) / "ver.db"
            self.eval_priv = pin_policy(self.db, "demo", evaluator_id="evaluator-a")
            s.configure_ci_policy(self.db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))
            eev, att = self._setup_task(good, contract=self._default_contract(), pin_checker=True, checker_version="2")
            with self.assertRaisesRegex(s.SupervisorError, "not pinned"):
                s.evaluate_task(
                    self.db, task_id="SEM-1", evaluator_id="evaluator-a",
                    evaluator_workspace_id="wt-e", verdict="passed", evidence=eev, now=104,
                    trusted_result_reader=lambda _: good, attestation=att,
                    semantic_checkers={SYNTHETIC_LINE_COUNT: line_count_checker(lambda _: self.raw_input)},
                )

        # Invalid contract in payload
        with tempfile.TemporaryDirectory() as td:
            self.db = Path(td) / "badc.db"
            self.eval_priv = pin_policy(self.db, "demo", evaluator_id="evaluator-a")
            s.configure_ci_policy(self.db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))
            eev, att = self._setup_task(good, contract={"bad": "contract"}, pin_checker=False)
            with self.assertRaisesRegex(s.SupervisorError, "invalid semantic contract"):
                s.evaluate_task(
                    self.db, task_id="SEM-1", evaluator_id="evaluator-a",
                    evaluator_workspace_id="wt-e", verdict="passed", evidence=eev, now=104,
                    trusted_result_reader=lambda _: good, attestation=att,
                    semantic_checkers={},
                )
