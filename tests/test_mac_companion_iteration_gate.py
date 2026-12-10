"""White-box negative paths for F004 per-attempt evidence binding."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from mac_companion import supervisor as s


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
        self.claim()

    def claim(self, now=100):
        return s.claim_next(self.db, builder_id="builder-a", workspace_id="builder-wt", now=now)

    def submit(self, evidence, now=101):
        return s.submit_for_evaluation(self.db, task_id="ITER-001",
                                       builder_id="builder-a", evidence=evidence, now=now)

    def review(self, evidence, verdict="passed", now=102):
        return s.evaluate_task(self.db, task_id="ITER-001", evaluator_id="evaluator-a",
                               evaluator_workspace_id="eval-wt", verdict=verdict,
                               evidence=evidence, now=now)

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
        self.assertEqual(self.review(reports(role="eval"))["status"], "completed")
