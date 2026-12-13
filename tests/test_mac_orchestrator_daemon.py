import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

from mac_orchestrator.daemon import run_forever


class DaemonBWorkerTests(unittest.TestCase):
    def test_stops_without_polling_when_stop_is_already_set(self):
        stop = threading.Event()
        stop.set()
        poll = Mock()
        run_forever(supervisor_db=Path("/tmp/supervisor.sqlite3"), stop=stop, poll_once_fn=poll)
        poll.assert_not_called()

    def test_successful_poll_uses_normal_interval(self):
        stop = threading.Event()
        poll = Mock(return_value={"schema_version": "1", "status": "ok", "accepted_count": 1, "duplicate_count": 0})
        delays = []
        def wait(delay):
            delays.append(delay)
            stop.set()
            return True
        stop.wait = wait
        run_forever(supervisor_db=Path("/tmp/supervisor.sqlite3"), stop=stop,
                    interval=30, poll_once_fn=poll)
        poll.assert_called_once_with(supervisor_db=Path("/tmp/supervisor.sqlite3"))
        self.assertEqual(delays, [30])

    def test_failures_back_off_and_success_resets_interval(self):
        stop = threading.Event()
        results = iter([
            {"status": "error", "error_type": "InboxError"},
            {"status": "error", "error_type": "Timeout"},
            {"schema_version": "1", "status": "ok", "accepted_count": 0, "duplicate_count": 0},
        ])
        poll = Mock(side_effect=lambda **_: next(results))
        delays = []
        def wait(delay):
            delays.append(delay)
            if len(delays) == 3:
                stop.set()
            return stop.is_set()
        stop.wait = wait
        run_forever(supervisor_db=Path("/tmp/supervisor.sqlite3"), stop=stop,
                    interval=30, max_interval=120, poll_once_fn=poll)
        self.assertEqual(delays, [60, 120, 30])
        self.assertEqual(poll.call_count, 3)

    def test_unknown_result_schema_is_treated_as_degraded(self):
        stop = threading.Event()
        poll = Mock(return_value={"schema_version": "99", "status": "ok"})
        delays = []
        def wait(delay):
            delays.append(delay)
            stop.set()
            return True
        stop.wait = wait
        run_forever(supervisor_db=Path("/tmp/supervisor.sqlite3"), stop=stop,
                    interval=30, poll_once_fn=poll)
        self.assertEqual(delays, [60])

    def test_invalid_interval_rejected(self):
        with self.assertRaises(ValueError):
            run_forever(supervisor_db=Path("/tmp/supervisor.sqlite3"),
                        stop=threading.Event(), interval=1)

    def test_unexpected_programming_error_is_not_hidden(self):
        def broken(**_):
            raise RuntimeError("fixture")
        with self.assertRaisesRegex(RuntimeError, "fixture"):
            run_forever(supervisor_db=Path("/tmp/supervisor.sqlite3"),
                        stop=threading.Event(), poll_once_fn=broken)


if __name__ == "__main__":
    unittest.main()
