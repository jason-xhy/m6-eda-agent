"""Requirements-driven F004 tests using only the public supervisor API.

Reports below are synthetic fixtures for the gate; no external CI is implied.
"""
import tempfile
import unittest
from pathlib import Path

from mac_companion.supervisor import (
    SupervisorError, create_task, claim_next, submit_for_evaluation,
    evaluate_task, get_task,
)


def evidence(attempt, role, *, white="passed"):
    records = {}
    for suite, status in (("blackbox", "passed"), ("whitebox", white)):
        records[suite] = {
            "status": status, "run_ref": f"{role}:{attempt}:{suite}",
            "report_sha256": "d" * 64, "passed": int(status == "passed"),
            "failed": int(status == "failed"), "skipped": 0,
        }
    return {"iteration_tests": {"attempt": attempt,
                               "candidate_commit": ("a" if attempt == 1 else "c") * 40,
                               **records}}


class IterationContractTests(unittest.TestCase):
    def test_each_iteration_tests_then_independent_review_then_next_task(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "state.db"
            for task_id, deps in (("ROUND-001", []), ("ROUND-002", ["ROUND-001"])):
                create_task(db, task_id=task_id, project_id="demo", kind="engineering",
                            title="test", objective="verify", acceptance_criteria=["both pass"],
                            depends_on=deps, now=100)
            def claim(now):
                return claim_next(db, builder_id="builder-a", workspace_id="wt-a", now=now)
            def submit(report, now):
                return submit_for_evaluation(db, task_id="ROUND-001", builder_id="builder-a",
                                             evidence=report, now=now)
            def review(report, verdict, now):
                return evaluate_task(db, task_id="ROUND-001", evaluator_id="reviewer-a",
                                     evaluator_workspace_id="wt-review", evidence=report,
                                     verdict=verdict, now=now)
            self.assertEqual(claim(100)["task_id"], "ROUND-001")
            with self.assertRaises(SupervisorError):
                submit({}, 101)
            submit(evidence(1, "builder", white="failed"), 102)
            with self.assertRaises(SupervisorError):
                review(evidence(1, "review"), "passed", 103)
            self.assertEqual(review(evidence(1, "review", white="failed"),
                                    "changes_requested", 104)["status"], "ready")
            self.assertEqual(get_task(db, "ROUND-002")["status"], "queued")
            self.assertEqual(claim(105)["attempt_count"], 2)
            with self.assertRaises(SupervisorError):
                submit(evidence(1, "builder"), 106)
            submit(evidence(2, "builder"), 107)
            self.assertEqual(review(evidence(2, "review"), "passed", 108)["status"], "completed")
            self.assertEqual(claim(109)["task_id"], "ROUND-002")
