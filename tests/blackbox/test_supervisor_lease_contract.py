"""Public API regression for concurrent claims and stale owner fencing."""
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from mac_companion import supervisor as s


def evidence(attempt):
    return {"iteration_tests": {"attempt": attempt, "candidate_commit": "a" * 40,
            **{suite: {"status": "passed", "run_ref": f"fixture:{attempt}:{suite}",
                       "report_sha256": "b" * 64, "passed": 1, "failed": 0, "skipped": 0}
               for suite in ("blackbox", "whitebox")}}}


class SupervisorLeaseContractTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "state.db"
        s.create_task(self.db, task_id="LEASE-001", project_id="demo", kind="engineering",
                      title="Fixture", objective="Fence stale owners",
                      acceptance_criteria=["Current lease only"], now=100)

    def test_two_concurrent_claims_have_one_winner(self):
        barrier = threading.Barrier(2, timeout=5)

        def claim(index):
            barrier.wait()
            return s.claim_next(self.db, builder_id=f"builder-{index}",
                                workspace_id=f"workspace-{index}", now=100, lease_seconds=30)

        with ThreadPoolExecutor(max_workers=2) as pool:
            claims = list(pool.map(claim, (1, 2)))
        winners = [claim for claim in claims if claim is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(winners[0]["attempt_count"], 1)
        self.assertEqual(s.get_task(self.db, "LEASE-001")["builder_id"],
                         winners[0]["builder_id"])

    def test_reclaimed_task_rejects_old_attempt_even_with_same_identity(self):
        owner = {"task_id": "LEASE-001", "builder_id": "same-builder",
                 "workspace_id": "same-workspace"}
        first = s.claim_next(self.db, builder_id=owner["builder_id"],
                             workspace_id=owner["workspace_id"], now=100, lease_seconds=30)
        self.assertEqual(first["attempt_count"], 1)
        self.assertEqual(s.recover_expired_tasks(self.db, now=130), ["LEASE-001"])
        s.reconcile_interrupted(self.db, task_id="LEASE-001", decision="resume",
                                actor_id="operator", now=131)
        second = s.claim_next(self.db, builder_id=owner["builder_id"],
                              workspace_id=owner["workspace_id"], now=132, lease_seconds=30)
        self.assertEqual(second["attempt_count"], 2)
        digest = s.save_checkpoint(self.db, **owner, attempt=2, checkpoint={"step": 2}, now=133)
        before = s.get_task(self.db, "LEASE-001")
        events = s.task_events(self.db, "LEASE-001")

        for bad_owner, attempt in ((owner, 1), ({**owner, "workspace_id": "other-wt"}, 2)):
            with self.subTest(owner=bad_owner, attempt=attempt):
                with self.assertRaises(s.SupervisorError):
                    s.heartbeat(self.db, **bad_owner, attempt=attempt, now=134)
                with self.assertRaises(s.SupervisorError):
                    s.save_checkpoint(self.db, **bad_owner, attempt=attempt,
                                      checkpoint={"step": "stale"}, now=134)
                with self.assertRaises(s.SupervisorError):
                    s.submit_for_evaluation(self.db, **bad_owner, attempt=attempt,
                                            evidence=evidence(2), now=134)
        self.assertEqual(s.get_task(self.db, "LEASE-001"), before)
        self.assertEqual(s.task_events(self.db, "LEASE-001"), events)
        self.assertEqual(before["checkpoint_sha256"], digest)
        self.assertEqual(s.heartbeat(self.db, **owner, attempt=2, now=135, lease_seconds=60), 195)
        s.submit_for_evaluation(self.db, **owner, attempt=2, evidence=evidence(2), now=136)
        self.assertEqual(s.get_task(self.db, "LEASE-001")["status"], "awaiting_evaluation")
        self.assertEqual(s.task_events(self.db, "LEASE-001")[-1]["details"]["attempt"], 2)


if __name__ == "__main__":
    unittest.main()
