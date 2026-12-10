"""White-box fault injection at the internal commit/observation boundaries."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mac_companion import delivery, supervisor, watchdog, status_sync
from mac_companion.cloud_probe import ProbeError


class FaultPathTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tasks = self.root / "tasks.db"
        self.messages = self.root / "messages.db"
        self.status = self.root / "status.json"
        supervisor.create_task(self.tasks, task_id="FAULT-TASK", project_id="demo",
                               kind="research", title="test", objective="verify",
                               acceptance_criteria=["verify"], now=100)
        supervisor.claim_next(self.tasks, builder_id="builder-a", workspace_id="wt-a",
                              now=100, lease_seconds=30)
        delivery.enqueue(self.messages, message_id="FAULT-MSG", transport="chatgpt.ui",
                         payload={"data": "test"}, now=100)
        delivery.claim_next(self.messages, transport="chatgpt.ui",
                            now=100, lease_seconds=30)

    def scan(self, now=130):
        return watchdog.tick(self.tasks, self.messages, self.status, now=now)

    def test_crash_after_task_expiration_before_message_expiration(self):
        with patch.object(watchdog, "recover_expired_sends", side_effect=OSError("injected")):
            with self.assertRaises(OSError):
                self.scan()
        self.assertEqual(supervisor.get_task(self.tasks, "FAULT-TASK")["status"], "interrupted")
        self.assertEqual(delivery.get_delivery(self.messages, "FAULT-MSG")["status"], "sending")
        recovered = self.scan()
        self.assertEqual(recovered["newly_interrupted_tasks"], 0)
        self.assertEqual(recovered["newly_unknown_messages"], 1)
        self.assertEqual(recovered["task_counts"]["interrupted"], 1)

    def test_crash_after_both_commits_before_snapshot_write(self):
        with patch.object(watchdog, "_atomic_json", side_effect=OSError("injected")):
            with self.assertRaises(OSError):
                self.scan()
        self.assertFalse(self.status.exists())
        again = self.scan()
        self.assertEqual(again["task_counts"]["interrupted"], 1)
        self.assertEqual(again["message_counts"]["unknown"], 1)
        self.assertEqual(again["newly_interrupted_tasks"], 0)
        self.assertEqual(again["newly_unknown_messages"], 0)
        events = supervisor.task_events(self.tasks, "FAULT-TASK")
        self.assertEqual(sum(e["event_type"] == "lease_expired" for e in events), 1)

    def test_expired_owner_cannot_write_heartbeat_or_checkpoint(self):
        self.scan()
        with self.assertRaises(supervisor.SupervisorError):
            supervisor.heartbeat(self.tasks, task_id="FAULT-TASK",
                                 builder_id="builder-a", now=131)
        with self.assertRaises(supervisor.SupervisorError):
            supervisor.save_checkpoint(self.tasks, task_id="FAULT-TASK",
                                       builder_id="builder-a", checkpoint={}, now=131)

    def test_unknown_delivery_cannot_be_acknowledged_without_reconciliation(self):
        self.scan()
        with self.assertRaises(delivery.DeliveryError):
            delivery.acknowledge(self.messages, message_id="FAULT-MSG",
                                 receipt="chat:late", now=131)
        self.assertEqual(delivery.get_delivery(self.messages, "FAULT-MSG")["status"], "unknown")

    def test_nonfinite_or_negative_time_never_creates_a_lease(self):
        for stamp in (float("nan"), float("inf"), -1):
            with self.subTest(stamp=stamp):
                with self.assertRaises(delivery.DeliveryError):
                    delivery.claim_next(self.messages, transport="chatgpt.ui", now=stamp)
                with self.assertRaises(supervisor.SupervisorError):
                    supervisor.recover_expired_tasks(self.tasks, now=stamp)
        self.assertEqual(supervisor.get_task(self.tasks, "FAULT-TASK")["status"], "running")
        self.assertEqual(delivery.get_delivery(self.messages, "FAULT-MSG")["status"], "sending")

    def test_snapshot_validator_rejects_malformed_and_duplicate_keys(self):
        for raw in (b"", b"{", b'{"schema_version":"1","schema_version":"1"}'):
            with self.subTest(raw=raw):
                with self.assertRaises(ProbeError):
                    status_sync.validate_snapshot(raw)
        data = self.scan()
        for key, value in (("observed_at", float("inf")),
                           ("newly_unknown_messages", True),
                           ("heartbeat_timeout_seconds", 0),
                           ("workers", {}),
                           ("task_counts", {"running": 1})):
            with self.subTest(key=key):
                bad = dict(data, **{key: value})
                with self.assertRaises(ProbeError):
                    status_sync.validate_snapshot(json.dumps(bad).encode())
