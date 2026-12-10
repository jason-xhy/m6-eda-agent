import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from mac_companion.delivery import claim_next as claim_message, enqueue, get_delivery
from mac_companion.supervisor import (
    claim_next, create_task, get_task, heartbeat, record_worker_heartbeat,
    save_checkpoint, task_events,
)
from mac_companion.watchdog import tick, run_forever
from mac_companion.daemon import run_forever as run_daemon


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tasks = self.root / "tasks.sqlite3"
        self.messages = self.root / "delivery.sqlite3"
        self.status = self.root / "status.json"

    def task(self, task_id="TASK-001"):
        create_task(self.tasks, task_id=task_id, project_id="demo",
                    kind="research", title="private title", objective="private objective",
                    acceptance_criteria=["verify"], now=100)
        return claim_next(self.tasks, builder_id="builder-a", workspace_id="wt-a",
                          now=100, lease_seconds=30)

    def scan(self, now, **kwargs):
        return tick(self.tasks, self.messages, self.status, now=now, **kwargs)

    def test_independent_tick_expires_both_leases_without_replay(self):
        self.task()
        enqueue(self.messages, message_id="MSG-001", transport="chatgpt.ui",
                payload={"prompt": "private prompt"}, now=100)
        claim_message(self.messages, transport="chatgpt.ui", now=100, lease_seconds=30)
        self.assertEqual(self.scan(129)["newly_interrupted_tasks"], 0)
        summary = self.scan(130)
        self.assertEqual(summary["newly_interrupted_tasks"], 1)
        self.assertEqual(summary["newly_unknown_messages"], 1)
        self.assertEqual(get_task(self.tasks, "TASK-001")["status"], "interrupted")
        self.assertEqual(get_delivery(self.messages, "MSG-001")["status"], "unknown")
        self.assertIsNone(claim_message(self.messages, transport="chatgpt.ui", now=500))
        self.assertIsNone(claim_next(self.tasks, builder_id="builder-b",
                                     workspace_id="wt-b", now=500))
        self.assertEqual(self.scan(501)["newly_interrupted_tasks"], 0)
        events = task_events(self.tasks, "TASK-001")
        expired = [e for e in events if e["event_type"] == "lease_expired"]
        self.assertEqual(len(expired), 1)
        self.assertEqual(expired[0]["details"]["workspace_id"], "wt-a")

    def test_worker_freshness_distinguishes_unobserved_stale_and_clock_anomaly(self):
        record_worker_heartbeat(self.tasks, worker="daemon-a", phase="polling", now=100)
        record_worker_heartbeat(self.tasks, worker="daemon-a", phase="idle", now=99)
        fresh = self.scan(110, heartbeat_timeout=30)["workers"]
        self.assertEqual(fresh["daemon-a"], {"phase": "polling", "freshness": "recent"})
        self.assertEqual(fresh["daemon-b"]["phase"], "unobserved")
        self.assertEqual(self.scan(130, heartbeat_timeout=30)["workers"]["daemon-a"]["freshness"], "stale")
        self.assertEqual(self.scan(90)["workers"]["daemon-a"]["freshness"], "clock_anomaly")

    def test_heartbeat_does_not_mask_lack_of_progress(self):
        self.task()
        heartbeat(self.tasks, task_id="TASK-001", builder_id="builder-a", workspace_id="wt-a", attempt=1, now=120, lease_seconds=300)
        self.assertEqual(self.scan(121, progress_timeout=20)["running_without_progress"], 1)
        save_checkpoint(self.tasks, task_id="TASK-001", builder_id="builder-a", workspace_id="wt-a", attempt=1,
                        checkpoint={"private": "data"}, now=122)
        self.assertEqual(self.scan(123, progress_timeout=20)["running_without_progress"], 0)

    def test_snapshot_contains_counts_not_private_data(self):
        self.task()
        enqueue(self.messages, message_id="MSG-001", transport="chatgpt.ui",
                payload={"prompt": "private prompt"}, now=100)
        summary = self.scan(101)
        raw = self.status.read_text()
        for secret in ("private title", "private objective", "private prompt",
                       "TASK-001", "MSG-001", "wt-a", "builder-a"):
            self.assertNotIn(secret, raw)
        self.assertEqual(json.loads(raw), summary)
        self.assertEqual(self.status.stat().st_mode & 0o777, 0o600)

    def test_invalid_or_overlapping_paths_fail_before_expiration(self):
        self.task()
        with self.assertRaises(ValueError):
            tick(self.tasks, self.messages, self.tasks, now=200)
        with self.assertRaises(ValueError):
            self.scan(float("nan"))
        self.assertEqual(get_task(self.tasks, "TASK-001")["status"], "running")

    def test_periodic_loop_calls_tick_and_respects_stop(self):
        stop = threading.Event()
        def scan(*args, **kwargs):
            stop.set()
            return {"schema_version": "1"}
        with patch("builtins.print") as printer:
            run_forever(self.tasks, self.messages, self.status, stop=stop, scan=scan)
        printer.assert_called_once()

    def test_a_records_heartbeat_only_when_configured(self):
        stop = threading.Event()
        def poll(*args, **kwargs):
            stop.set()
            return {"status": "ok"}
        run_daemon(self.root / "a", stop=stop, poll=poll, supervisor_db=self.tasks)
        self.assertEqual(self.scan(100)["workers"]["daemon-a"]["phase"], "stopped")
