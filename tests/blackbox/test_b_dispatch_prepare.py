"""Public-interface integration: a validated intake is durably prepared, not sent."""
import tempfile
import unittest
from pathlib import Path

from mac_companion import delivery, supervisor
from mac_orchestrator.dispatch_prepare import prepare_intake_result
from mac_orchestrator.supervisor_intake import import_cloud_task


def fixture(task_id):
    return {
        "schema_version": "1", "task_id": task_id, "title": "Fixture task",
        "session_backend": "chatgpt_ui", "mode": "read_only",
        "repository": "jason-xhy/m6-eda-agent",
        "branch": "eda/h001-readonly-integration",
        "objective": "Inspect the synthetic demonstration.",
        "acceptance_criteria": ["Record bounded evidence"],
        "allowed_tools": ["companion.health"],
        "max_runtime_minutes": 10, "max_tool_calls": 5,
        "expires_at": "2070-01-01T00:00:00+00:00",
    }


def receipt(task, created=True, manifest="b"*64, source="c"*40):
    item = {"task_id": task["task_id"], "backend": "chatgpt_ui",
            "manifest_sha256": manifest, "source_commit_sha": source,
            "supervisor_status": task["status"]}
    return {"schema_version": "1", "status": "ok",
            "accepted_count": int(created), "duplicate_count": int(not created),
            "accepted": [item] if created else [], "duplicates": [] if created else [item],
            "sessions_created": 0}


class BPreparationContractTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.tasks = root / "tasks" / "supervisor.db"
        self.messages = root / "messages" / "delivery.db"

    def create(self, task_id="DEMO-TASK-001"):
        task, created = import_cloud_task(self.tasks, task=fixture(task_id),
                                          manifest_sha256="b"*64, source_commit_sha="c"*40)
        return receipt(task, created)

    def test_intake_to_durable_queue_is_idempotent_without_claiming_task(self):
        accepted = self.create()
        first = prepare_intake_result(self.tasks, self.messages, accepted)
        self.assertEqual((first["created"], first["messages_sent"], first["sessions_created"]), (1, 0, 0))
        second = prepare_intake_result(self.tasks, self.messages, self.create())
        self.assertEqual((second["created"], second["existing"]), (0, 1))
        self.assertEqual(supervisor.get_task(self.tasks, "DEMO-TASK-001")["status"], "ready")
        self.assertEqual(delivery.delivery_summary(self.messages)["pending"], 1)
        queued = delivery.claim_next(self.messages, transport="chatgpt.ui")
        self.assertEqual(queued["payload"]["task_id"], "DEMO-TASK-001")
        self.assertFalse(queued["payload"]["api_call"])

    def test_stale_ready_observation_does_not_prepare_cancelled_task(self):
        observed = self.create()
        supervisor.cancel_task(self.tasks, task_id="DEMO-TASK-001", actor_id="operator")
        result = prepare_intake_result(self.tasks, self.messages, observed)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["created"], 0)
        self.assertIsNone(delivery.claim_next(self.messages, transport="chatgpt.ui"))

    def test_ambiguous_delivery_is_not_reset_on_repeated_poll(self):
        prepare_intake_result(self.tasks, self.messages, self.create())
        queued = delivery.claim_next(self.messages, transport="chatgpt.ui", lease_seconds=30)
        delivery.recover_expired_sends(self.messages, now=queued["lease_until"])
        second = prepare_intake_result(self.tasks, self.messages, self.create())
        self.assertEqual(second["existing"], 1)
        self.assertEqual(delivery.delivery_summary(self.messages)["unknown"], 1)
        self.assertIsNone(delivery.claim_next(self.messages, transport="chatgpt.ui"))

    def test_bad_receipt_does_not_prevent_other_valid_task_preparation(self):
        bad = self.create("DEMO-TASK-001")
        good = self.create("DEMO-TASK-002")
        bad["accepted"][0]["manifest_sha256"] = "e"*64
        combined = {**bad, "accepted_count": 2, "accepted": bad["accepted"] + good["accepted"]}
        result = prepare_intake_result(self.tasks, self.messages, combined)
        self.assertEqual((result["status"], result["blocked"], result["created"]), ("partial", 1, 1))
        queued = delivery.claim_next(self.messages, transport="chatgpt.ui")
        self.assertEqual(queued["payload"]["task_id"], "DEMO-TASK-002")


if __name__ == "__main__":
    unittest.main()
