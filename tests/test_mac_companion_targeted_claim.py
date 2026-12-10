"""White-box guards for targeted claims and paired-bootstrap failure boundaries."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from mac_companion import delivery, supervisor


class TargetedClaimTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.tasks = root / "tasks" / "supervisor.db"
        self.messages = root / "messages" / "delivery.db"
        self.task = supervisor.create_task(
            self.tasks, task_id="TARGET-001", project_id="demo", kind="engineering",
            title="Target", objective="Validate exact claim", acceptance_criteria=["Verify"],
            payload={"sample": True}, now=100)
        supervisor.create_task(
            self.tasks, task_id="OTHER-001", project_id="demo", kind="engineering",
            title="Other", objective="Leave untouched", acceptance_criteria=["Verify"],
            priority=100, now=100)
        delivery.enqueue(self.messages, message_id="message-other", transport="chatgpt.ui",
                         payload={"sample": "other"}, now=100)
        delivery.enqueue(self.messages, message_id="message-target", transport="chatgpt.ui",
                         payload={"sample": "target"}, now=101)
        self.digest = delivery.get_delivery(self.messages, "message-target")["payload_sha256"]

    def task_claim(self, **overrides):
        args = dict(builder_id="builder-a", workspace_id="workspace-a", now=110,
                    target_task_id="TARGET-001", expected_payload_sha256=self.task["payload_sha256"],
                    expected_attempt_count=0)
        args.update(overrides)
        return supervisor.claim_next(self.tasks, **args)

    def message_claim(self, **overrides):
        args = dict(transport="chatgpt.ui", now=110, target_message_id="message-target",
                    expected_payload_sha256=self.digest)
        args.update(overrides)
        return delivery.claim_next(self.messages, **args)

    def test_task_claim_pins_are_mandatory_and_validated(self):
        for override in ({"target_task_id": None}, {"expected_payload_sha256": None},
                         {"expected_payload_sha256": "bad"}, {"expected_attempt_count": None},
                         {"expected_attempt_count": True}, {"expected_attempt_count": 11},
                         {"target_task_id": "../other"}):
            with self.subTest(override=override), self.assertRaises(supervisor.SupervisorError):
                self.task_claim(**override)
        self.assertEqual(supervisor.get_task(self.tasks, "TARGET-001")["attempt_count"], 0)

    def test_task_pin_mismatch_never_falls_back(self):
        for override in ({"target_task_id": "MISSING-001"},
                         {"expected_attempt_count": 1},
                         {"expected_payload_sha256": "f"*64}):
            self.assertIsNone(self.task_claim(**override))
        self.assertEqual(supervisor.get_task(self.tasks, "OTHER-001")["status"], "ready")
        self.assertEqual(supervisor.get_task(self.tasks, "TARGET-001")["status"], "ready")
        self.assertEqual(self.task_claim()["task_id"], "TARGET-001")
        self.assertIsNone(self.task_claim())
        self.assertEqual(supervisor.get_task(self.tasks, "OTHER-001")["status"], "ready")

    def test_targeted_claim_rejects_corrupted_task_before_mutation(self):
        with closing(sqlite3.connect(self.tasks)) as db, db:
            db.execute("UPDATE tasks SET payload_json='{}' WHERE task_id='TARGET-001'")
        with self.assertRaisesRegex(supervisor.SupervisorError, "digest mismatch"):
            self.task_claim()
        self.assertEqual(supervisor.get_task(self.tasks, "TARGET-001")["status"], "ready")

    def test_message_pin_validation(self):
        for override in ({"target_message_id": None}, {"expected_payload_sha256": None},
                         {"expected_payload_sha256": "bad"}, {"target_message_id": "../other"}):
            with self.subTest(override=override), self.assertRaises(delivery.DeliveryError):
                self.message_claim(**override)
        self.assertEqual(delivery.get_delivery(self.messages, "message-target")["attempts"], 0)

    def test_wrong_digest_due_time_or_id_never_claims_other_message(self):
        for override in ({"target_message_id": "message-missing"},
                         {"expected_payload_sha256": "f"*64}, {"now": 100},
                         {"transport": "other.transport"}):
            self.assertIsNone(self.message_claim(**override))
        self.assertEqual(delivery.get_delivery(self.messages, "message-other")["status"], "pending")
        self.assertEqual(self.message_claim()["message_id"], "message-target")
        self.assertIsNone(self.message_claim())
        self.assertEqual(delivery.get_delivery(self.messages, "message-other")["status"], "pending")

    def test_tampered_target_message_is_not_claimed(self):
        with closing(sqlite3.connect(self.messages)) as db, db:
            db.execute("UPDATE deliveries SET payload_json='{}' WHERE message_id='message-target'")
        with self.assertRaisesRegex(delivery.DeliveryError, "digest mismatch"):
            self.message_claim()
        self.assertEqual(delivery.get_delivery(self.messages, "message-target")["status"], "failed")
        self.assertEqual(delivery.get_delivery(self.messages, "message-other")["status"], "pending")


if __name__ == "__main__":
    unittest.main()
