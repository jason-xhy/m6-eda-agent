"""Fault paths for the B preparation boundary and its foreground integration."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mac_companion.supervisor import SupervisorError
from mac_orchestrator import dispatch_prepare as p
from mac_orchestrator.daemon import run_forever


def result():
    return {"schema_version": "1", "status": "ok", "accepted_count": 1,
            "duplicate_count": 0, "accepted": [{
                "task_id": "FIXTURE-001", "backend": "chatgpt_ui",
                "manifest_sha256": "a"*64, "source_commit_sha": "b"*40,
                "supervisor_status": "ready",
            }], "duplicates": [], "sessions_created": 0}


class BPrepareFaultTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tasks = Path(temp.name) / "tasks.db"
        self.messages = Path(temp.name) / "messages.db"

    def test_malformed_receipts_fail_before_queue_write(self):
        bad_count = result()
        bad_count["accepted_count"] = True
        duplicate = result()
        duplicate["duplicates"] = [duplicate["accepted"][0]]
        duplicate["duplicate_count"] = 1
        bad_version = {**result(), "schema_version": "2"}
        bad_mode = result()
        bad_mode["accepted"][0]["backend"] = "openai_api"
        for bad in (bad_count, duplicate, bad_version, bad_mode):
            with self.subTest(bad=bad), patch.object(p, "enqueue_ready_task") as enqueue:
                with self.assertRaises(SupervisorError):
                    p.prepare_intake_result(self.tasks, self.messages, bad)
                enqueue.assert_not_called()

    def test_distinct_stores_required(self):
        with self.assertRaises(SupervisorError):
            p.prepare_intake_result(self.tasks, self.tasks, result())

    def test_preparation_fault_is_sanitized_and_task_not_claimed(self):
        with patch.object(p, "get_task", side_effect=OSError("private-path")), \
                patch.object(p, "enqueue_ready_task") as enqueue:
            response = p.prepare_intake_result(self.tasks, self.messages, result())
        self.assertEqual(response["blocked"], 1)
        self.assertNotIn("private-path", str(response))
        self.assertEqual(response["messages_sent"], 0)
        enqueue.assert_not_called()

    def test_daemon_prepares_only_after_success_and_never_after_stop(self):
        stop = threading.Event()
        poll = Mock(return_value=result())
        prepare = Mock(return_value={"status": "ok", "created": 1, "existing": 0, "skipped": 0})
        def wait(delay):
            stop.set()
            return True
        stop.wait = wait
        run_forever(supervisor_db=self.tasks, delivery_db=self.messages, stop=stop,
                    poll_once_fn=poll, prepare_fn=prepare)
        prepare.assert_called_once_with(self.tasks, self.messages, poll.return_value)
        stop.clear()
        prepare.reset_mock()
        def stopping_poll(**kwargs):
            stop.set()
            return result()
        run_forever(supervisor_db=self.tasks, delivery_db=self.messages, stop=stop,
                    poll_once_fn=stopping_poll, prepare_fn=prepare)
        prepare.assert_not_called()

    def test_daemon_reports_partial_prepare_and_continues(self):
        stop = threading.Event()
        poll = Mock(return_value=result())
        prepare = Mock(side_effect=[
            {"status": "partial"},
            {"status": "ok", "created": 1, "existing": 0, "skipped": 0},
        ])
        delays = []
        def wait(delay):
            delays.append(delay)
            if len(delays) == 2:
                stop.set()
            return stop.is_set()
        stop.wait = wait
        with patch("mac_orchestrator.daemon.record_worker_heartbeat") as heartbeat:
            run_forever(supervisor_db=self.tasks, delivery_db=self.messages, stop=stop,
                        poll_once_fn=poll, prepare_fn=prepare)
            heartbeat.assert_called_once_with(self.tasks, worker="daemon-b", phase="degraded")
        self.assertEqual(prepare.call_count, 2)

    def test_unsuccessful_poll_cannot_prepare(self):
        stop = threading.Event()
        def wait(delay):
            stop.set()
            return True
        stop.wait = wait
        prepare = Mock()
        run_forever(supervisor_db=self.tasks, delivery_db=self.messages, stop=stop,
                    poll_once_fn=Mock(return_value={"schema_version": "1", "status": "error"}),
                    prepare_fn=prepare)
        prepare.assert_not_called()


if __name__ == "__main__":
    unittest.main()
