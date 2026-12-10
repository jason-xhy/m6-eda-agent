"""White-box checks that rejected lease mutations leave no database writes."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from mac_companion import supervisor as s


class LeaseFencingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "state.db"
        s.create_task(self.db, task_id="FENCE-001", project_id="demo", kind="engineering",
                      title="Fixture", objective="Preserve state", acceptance_criteria=["verify"],
                      now=100)
        s.claim_next(self.db, builder_id="builder-a", workspace_id="wt-a", now=100,
                     lease_seconds=30)
        self.owner = {"task_id": "FENCE-001", "builder_id": "builder-a",
                      "workspace_id": "wt-a", "attempt": 1}

    def test_mandatory_identity_and_attempt_validation(self):
        for override in ({"attempt": True}, {"attempt": 0}, {"attempt": 11},
                         {"attempt": "1"}, {"workspace_id": None},
                         {"builder_id": "invalid identity"}):
            with self.subTest(override=override):
                with self.assertRaises(s.SupervisorError):
                    s.heartbeat(self.db, **{**self.owner, **override}, now=110)

    def test_legacy_calls_fail_instead_of_inferring_current_fence(self):
        with self.assertRaises(TypeError):
            s.heartbeat(self.db, task_id="FENCE-001", builder_id="builder-a", now=110)
        with self.assertRaises(TypeError):
            s.save_checkpoint(self.db, task_id="FENCE-001", builder_id="builder-a",
                              checkpoint={}, now=110)
        with self.assertRaises(TypeError):
            s.submit_for_evaluation(self.db, task_id="FENCE-001", builder_id="builder-a",
                                    evidence={}, now=110)

    def test_rejected_expired_or_wrong_fence_never_consumes_evidence(self):
        before = s.get_task(self.db, "FENCE-001")
        event_count = len(s.task_events(self.db, "FENCE-001"))
        report = {"iteration_tests": {"attempt": 1, "candidate_commit": "a" * 40,
                  **{suite: {"status": "passed", "run_ref": f"fixture:1:{suite}",
                             "report_sha256": "b" * 64, "passed": 1, "failed": 0, "skipped": 0}
                     for suite in ("blackbox", "whitebox")}}}
        for owner, now in (({**self.owner, "attempt": 2}, 110),
                           ({**self.owner, "workspace_id": "wt-b"}, 110),
                           (self.owner, 130)):
            with self.subTest(owner=owner, now=now):
                with self.assertRaises(s.SupervisorError):
                    s.heartbeat(self.db, **owner, now=now)
                with self.assertRaises(s.SupervisorError):
                    s.save_checkpoint(self.db, **owner, checkpoint={"bad": True}, now=now)
                with self.assertRaises(s.SupervisorError):
                    s.submit_for_evaluation(self.db, **owner, evidence=report, now=now)
        self.assertEqual(s.get_task(self.db, "FENCE-001"), before)
        self.assertEqual(len(s.task_events(self.db, "FENCE-001")), event_count)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM iteration_submissions").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM iteration_test_runs").fetchone()[0], 0)
        s.submit_for_evaluation(self.db, **self.owner, evidence=report, now=111)
        self.assertEqual(s.get_task(self.db, "FENCE-001")["status"], "awaiting_evaluation")


if __name__ == "__main__":
    unittest.main()
