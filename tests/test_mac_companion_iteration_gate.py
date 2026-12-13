"""White-box negative paths for F004 per-attempt evidence binding."""
import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from mac_companion.ci_evidence import Policy, EvidenceError

from mac_companion import supervisor as s
from tests.governance_fixture import arch_report, attest, pin_policy


def reports(attempt=1, role="builder", commit="a" * 40, status="passed"):
    return {"iteration_tests": {
        "attempt": attempt, "candidate_commit": commit,
        **{name: {"status": status, "run_ref": f"{role}:{attempt}:{name}",
                  "report_sha256": "b" * 64, "passed": int(status == "passed"),
                  "failed": int(status == "failed"), "skipped": 0}
           for name in ("blackbox", "whitebox")}
    }}


class IterationGateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "state.db"
        s.create_task(self.db, task_id="ITER-001", project_id="demo", kind="engineering",
                      title="test", objective="verify", acceptance_criteria=["both suites"],
                      now=100)
        self.eval_key = pin_policy(self.db, "demo", evaluator_id="evaluator-a")
        self.claim()

    def verify_fixture(self, attempt=1, role="builder", run_id=None, evidence=None):
        s.configure_ci_policy(self.db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))
        run_id = run_id if run_id is not None else 100 * attempt + (1 if role == "builder" else 2)
        evidence = reports(attempt=attempt, role="builder" if role == "builder" else "eval") if evidence is None else evidence
        with patch.object(s, "verify_run", return_value=evidence):
            return s.verify_iteration_ci(self.db, task_id="ITER-001", attempt=attempt,
                                         role=role, run_id=run_id, now=105)

    def verify_both(self, attempt=1):
        self.verify_fixture(attempt)
        self.verify_fixture(attempt, "evaluator")

    def claim(self, now=100):
        return s.claim_next(self.db, builder_id="builder-a", workspace_id="builder-wt", now=now)

    def submit(self, evidence, now=101):
        if (isinstance(evidence, dict) and isinstance(evidence.get("iteration_tests"), dict)
                and "architecture_review" not in evidence):
            it = evidence["iteration_tests"]
            attempt = it.get("attempt")
            commit = it.get("candidate_commit")
            if type(attempt) is int and attempt >= 1 and isinstance(commit, str) and len(commit) == 40:
                evidence = dict(evidence, architecture_review=arch_report(
                    "builder", "builder-a", "builder-wt", "ITER-001", attempt, commit,
                ))
        return s.submit_for_evaluation(self.db, task_id="ITER-001",
                                       builder_id="builder-a", evidence=evidence, now=now)

    def review(self, evidence, verdict="passed", now=102):
        task = s.get_task(self.db, "ITER-001")
        attempt = max(1, task["attempt_count"])
        commit = None
        if isinstance(evidence, dict) and isinstance(evidence.get("iteration_tests"), dict):
            it = evidence["iteration_tests"]
            cand = it.get("candidate_commit")
            if isinstance(cand, str) and len(cand) == 40 and all(c in "0123456789abcdef" for c in cand):
                commit = cand
                if "architecture_review" not in evidence and verdict == "passed":
                    evidence = dict(evidence, architecture_review=arch_report(
                        "evaluator", "evaluator-a", "eval-wt", "ITER-001", attempt, commit,
                    ))
        att = attest(
            self.eval_key, "eval-key-1", project_id="demo", task_id="ITER-001",
            attempt=attempt, candidate_commit=commit, evaluator_id="evaluator-a",
            evaluator_workspace_id="eval-wt", verdict=verdict, evidence=evidence,
        )
        return s.evaluate_task(self.db, task_id="ITER-001", evaluator_id="evaluator-a",
                               evaluator_workspace_id="eval-wt", verdict=verdict,
                               evidence=evidence, now=now, attestation=att)

    def state(self):
        return s.get_task(self.db, "ITER-001")["status"]

    def test_missing_or_invalid_suite_evidence_does_not_advance(self):
        invalid = [{}, [], reports(attempt=2), reports(commit="main")]
        for field, value in (("status", "skipped"), ("passed", 0), ("failed", 1),
                             ("skipped", True), ("run_ref", ""), ("report_sha256", "bad")):
            data = reports()
            data["iteration_tests"]["blackbox"][field] = value
            invalid.append(data)
        data = reports()
        del data["iteration_tests"]["whitebox"]
        invalid.append(data)
        data = reports()
        data["iteration_tests"]["blackbox"]["status"] = "failed"
        invalid.append(data)
        data = reports()
        data["iteration_tests"]["whitebox"]["run_ref"] = data["iteration_tests"]["blackbox"]["run_ref"]
        invalid.append(data)
        data = reports()
        data["iteration_tests"]["blackbox"] = None
        invalid.append(data)
        for evidence in invalid:
            with self.subTest(evidence=evidence), self.assertRaises(s.SupervisorError):
                self.submit(evidence)
            self.assertEqual(self.state(), "running")
        self.submit(reports())
        self.assertEqual(self.state(), "awaiting_evaluation")

    def test_review_rejects_other_commit_replayed_runs_and_failed_suite(self):
        self.submit(reports())
        for evidence in ({}, reports(role="eval", commit="c" * 40),
                         reports(role="builder"), reports(role="eval", status="failed"),
                         reports(role="eval", status="blocked")):
            with self.subTest(evidence=evidence), self.assertRaises(s.SupervisorError):
                self.review(evidence)
            self.assertEqual(self.state(), "awaiting_evaluation")
        self.verify_both()
        done = self.review(reports(role="eval"))
        self.assertEqual(done["status"], "completed")
        event = s.task_events(self.db, "ITER-001")[-1]["details"]
        self.assertEqual(event["attempt"], 1)
        self.assertEqual(event["candidate_commit"], "a" * 40)

    def test_failed_builder_cannot_be_passed_even_with_green_review(self):
        self.submit(reports(status="failed"))
        with self.assertRaises(s.SupervisorError):
            self.review(reports(role="eval"))
        self.assertEqual(self.review(reports(role="eval"), verdict="changes_requested")["status"], "ready")

    def test_next_attempt_needs_fresh_run_refs_and_attempt_number(self):
        self.submit(reports())
        self.review(reports(role="eval", status="failed"), verdict="changes_requested")
        self.claim(now=103)
        with self.assertRaises(s.SupervisorError):
            self.submit(reports(), now=104)
        stale = reports()
        stale["iteration_tests"]["attempt"] = 2
        with self.assertRaisesRegex(s.SupervisorError, "already used"):
            self.submit(stale, now=104)
        self.submit(reports(attempt=2), now=104)
        self.verify_both(attempt=2)
        self.assertEqual(self.review(reports(attempt=2, role="eval"), now=105)["status"], "completed")

    def test_legacy_waiting_evaluation_can_only_be_disposed_as_nonpass(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE tasks SET status='awaiting_evaluation' WHERE task_id='ITER-001'")
        with self.assertRaisesRegex(s.SupervisorError, "missing iteration"):
            self.review(reports(role="eval"))
        with self.assertRaisesRegex(s.SupervisorError, "missing iteration"):
            self.review({}, verdict="changes_requested")
        done = self.review({"reason": "LEGACY_MISSING_ITERATION_TESTS"}, verdict="changes_requested")
        self.assertEqual(done["status"], "ready")

    def test_saved_submission_tampering_fails_closed(self):
        self.submit(reports())
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE iteration_submissions SET evidence_json='{}'")
        with self.assertRaisesRegex(s.SupervisorError, "digest mismatch"):
            self.review(reports(role="eval"))
        self.assertEqual(self.state(), "awaiting_evaluation")

    def test_failed_second_suite_does_not_consume_first_run_reference(self):
        self.submit(reports())
        data = reports(role="eval")
        data["iteration_tests"]["whitebox"]["run_ref"] = "builder:1:whitebox"
        with self.assertRaisesRegex(s.SupervisorError, "already used"):
            self.review(data)
        self.verify_both()
        self.assertEqual(self.review(reports(role="eval"))["status"], "completed")


    def test_green_metadata_is_not_a_completion_receipt(self):
        self.submit(reports())
        with self.assertRaisesRegex(s.SupervisorError, "verified CI evidence"):
            self.review(reports(role="eval"))
        self.verify_fixture()
        with self.assertRaisesRegex(s.SupervisorError, "verified CI evidence"):
            self.review(reports(role="eval"))
        self.verify_fixture(role="evaluator")
        altered = reports(role="eval")
        altered["iteration_tests"]["blackbox"]["passed"] = 9
        with self.assertRaisesRegex(s.SupervisorError, "verified CI evidence"):
            self.review(altered)
        self.assertEqual(self.review(reports(role="eval"))["status"], "completed")

    def test_pass_uses_injected_result_reader_and_checks_returned_bytes(self):
        body = b"fixture from a non-D004 result backend"
        binding = dict(project_id="demo", task_id="ITER-001", attempt=1, candidate="a" * 40)
        reference = dict(binding, result_sha256=hashlib.sha256(body).hexdigest())
        builder = dict(reports(), actual_tool_result=reference)
        review = dict(reports(role="eval"), actual_tool_result=reference,
                      architecture_review=arch_report(
                          "evaluator", "evaluator-a", "eval-wt", "ITER-001", 1, "a" * 40,
                      ))
        self.submit(builder)
        self.verify_fixture(evidence=builder)
        self.verify_fixture(role="evaluator", evidence=review)
        kwargs = dict(task_id="ITER-001", evaluator_id="evaluator-a", evaluator_workspace_id="eval-wt",
                      evidence=review, verdict="passed", now=106)
        with self.assertRaisesRegex(s.SupervisorError, "must return bytes"):
            att = attest(
                self.eval_key, "eval-key-1", project_id="demo", task_id="ITER-001",
                attempt=1, candidate_commit="a" * 40, evaluator_id="evaluator-a",
                evaluator_workspace_id="eval-wt", verdict="passed", evidence=review,
            )
            s.evaluate_task(self.db, **kwargs, trusted_result_reader=lambda _: "not bytes", attestation=att)
        self.assertEqual(self.state(), "awaiting_evaluation")
        with self.assertRaisesRegex(s.SupervisorError, "Builder result digest differs"):
            att = attest(
                self.eval_key, "eval-key-1", project_id="demo", task_id="ITER-001",
                attempt=1, candidate_commit="a" * 40, evaluator_id="evaluator-a",
                evaluator_workspace_id="eval-wt", verdict="passed", evidence=review,
            )
            s.evaluate_task(self.db, **kwargs, trusted_result_reader=lambda _: b"different bytes", attestation=att)
        self.assertEqual(self.state(), "awaiting_evaluation")

        def read(actual):
            self.assertEqual(actual._asdict(), binding)
            return body

        att = attest(
            self.eval_key, "eval-key-1", project_id="demo", task_id="ITER-001",
            attempt=1, candidate_commit="a" * 40, evaluator_id="evaluator-a",
            evaluator_workspace_id="eval-wt", verdict="passed", evidence=review,
        )
        self.assertEqual(s.evaluate_task(self.db, **kwargs, trusted_result_reader=read, attestation=att)["status"], "completed")

    def test_unconfigured_policy_and_changed_pin_fail_closed(self):
        self.submit(reports())
        with self.assertRaisesRegex(s.SupervisorError, "policy not configured"):
            s.verify_iteration_ci(self.db, task_id="ITER-001", attempt=1, role="builder", run_id=51)
        self.verify_fixture()
        with self.assertRaisesRegex(s.SupervisorError, "already pinned"):
            s.configure_ci_policy(self.db, project_id="demo", policy=Policy("other/repo", 41, "b" * 40))

    def test_run_cannot_be_reused_and_exact_repeat_is_idempotent(self):
        self.submit(reports())
        self.verify_fixture(run_id=51)
        self.verify_fixture(run_id=51)
        with self.assertRaisesRegex(s.SupervisorError, "already used"):
            self.verify_fixture(role="evaluator", run_id=51)
        self.verify_fixture(role="evaluator", run_id=52)
        with self.assertRaisesRegex(s.SupervisorError, "conflicting"):
            self.verify_fixture(role="evaluator", run_id=53)
        self.assertEqual(self.review(reports(role="eval"))["status"], "completed")

    def test_verifier_failure_and_mismatched_builder_receipt(self):
        self.submit(reports())
        s.configure_ci_policy(self.db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))
        with patch.object(s, "verify_run", side_effect=EvidenceError("bad artifact")):
            with self.assertRaisesRegex(s.SupervisorError, "verification failed"):
                s.verify_iteration_ci(self.db, task_id="ITER-001", attempt=1, role="builder", run_id=51)
        with self.assertRaisesRegex(s.SupervisorError, "differ"):
            self.verify_fixture(evidence=reports(role="different"))
        self.assertEqual(self.state(), "awaiting_evaluation")

    def test_verification_checks_freshness_for_each_role(self):
        self.submit(reports())
        s.configure_ci_policy(self.db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))
        for role, start, run_id in (("builder", 100, 51), ("evaluator", 101, 52)):
            evidence = reports(role="builder" if role == "builder" else "eval")
            with patch.object(s, "verify_run", return_value=evidence) as verify:
                s.verify_iteration_ci(self.db, task_id="ITER-001", attempt=1, role=role, run_id=run_id)
                self.assertEqual(verify.call_args.kwargs["not_before"], start)

    def test_state_change_during_verification_cannot_register_receipt(self):
        self.submit(reports())
        s.configure_ci_policy(self.db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))
        def interrupted(*args, **kwargs):
            self.review(reports(role="eval", status="failed"), verdict="changes_requested")
            return reports()
        with patch.object(s, "verify_run", side_effect=interrupted):
            with self.assertRaisesRegex(s.SupervisorError, "current awaiting"):
                s.verify_iteration_ci(self.db, task_id="ITER-001", attempt=1, role="builder", run_id=51)
        self.assertEqual(self.state(), "ready")
