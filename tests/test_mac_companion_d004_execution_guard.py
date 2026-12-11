"""White-box coverage of A's fence and the durable D004 call ledger."""
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from mac_companion.d004_execution import ExecutionGuard, ExecutionDenied
from mac_companion.d004_receipts import read_scope
from mac_companion.supervisor import SupervisorError, cancel_task, heartbeat
from mac_orchestrator.receipt_scope import digest
from tests.d004_execution_fixture import ARGS, DOC, active_task


class ExecutionGuardTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "tasks.sqlite3"
        self.now = 1000

    def prepare(self, **options):
        self.binding, self.scope = active_task(self.db, **options)
        self.guard = self.new_guard()

    def new_guard(self, *, task_id="FIXTURE-001", attempt=1):
        return ExecutionGuard(self.db, task_id, attempt, clock=lambda: self.now)

    def call(self, run, *, guard=None, scope=None):
        return (guard or self.guard).invoke(self.scope if scope is None else scope,
                                            "companion.eda.doc_api", ARGS, run)

    def incomplete_calls(self):
        with closing(sqlite3.connect(self.db)) as db:
            count, = db.execute("""SELECT COUNT(*) FROM d004_admissions
                                    WHERE scope=? AND receipt IS NULL""", (self.scope,)).fetchone()
        return count

    def test_last_slot_is_durably_reserved_before_runner_and_shared_across_instances(self):
        self.prepare(limit=1)
        started, release = Event(), Event()

        def run():
            started.set()
            if not release.wait(10):
                raise AssertionError("runner was not released")
            return DOC

        rejected = Mock()
        with ThreadPoolExecutor() as pool:
            first = pool.submit(self.call, run)
            try:
                self.assertTrue(started.wait(10))
                self.assertEqual(self.incomplete_calls(), 1)
                with self.assertRaises(ExecutionDenied):
                    self.call(rejected, guard=self.new_guard())
            finally:
                release.set()
            result = first.result(timeout=10)
        rejected.assert_not_called()
        self.assertEqual(read_scope(self.db, self.scope), [result["d004_receipt"]])
        with closing(sqlite3.connect(self.db)) as db:
            stored = db.execute("SELECT tool, parameters_sha256, result_sha256, admitted_at "
                                "FROM d004_admissions WHERE scope=?", (self.scope,)).fetchone()
        self.assertEqual(stored, ("companion.eda.doc_api", digest(ARGS), digest(DOC), self.now))

    def test_cancellation_linearizes_before_new_calls_and_keeps_admitted_outcome(self):
        self.prepare()
        rejected = Mock()

        def run():
            with self.assertRaises(SupervisorError):
                cancel_task(self.db, task_id="FIXTURE-001", actor_id="local-operator",
                            expected_running_attempt=2, now=self.now)
            cancel_task(self.db, task_id="FIXTURE-001", actor_id="local-operator",
                        expected_running_attempt=1, now=self.now)
            with self.assertRaises(ExecutionDenied):
                self.call(rejected)
            return DOC

        result = self.call(run)
        rejected.assert_not_called()
        self.assertEqual(read_scope(self.db, self.scope), [result["d004_receipt"]])

    def test_wrong_task_wrong_attempt_and_wrong_scope_leave_budget_untouched(self):
        self.prepare(limit=1)
        run = Mock(return_value=DOC)
        for guard, scope in ((self.new_guard(task_id="UNKNOWN"), self.scope),
                             (self.new_guard(attempt=2), self.scope),
                             (self.guard, "0" * 64)):
            with self.subTest(scope=scope, task=guard.task_id, attempt=guard.attempt):
                with self.assertRaises(ExecutionDenied):
                    self.call(run, guard=guard, scope=scope)
        run.assert_not_called()
        self.call(run)
        run.assert_called_once_with()

    def test_manifest_expiry_precedes_live_lease(self):
        self.prepare(expiry=1050)
        self.now = 1050
        run = Mock()
        with self.assertRaises(ExecutionDenied):
            self.call(run)
        run.assert_not_called()

    def test_lease_expiry_precedes_manifest(self):
        self.prepare(lease=30)
        self.now = 1030
        run = Mock()
        with self.assertRaises(ExecutionDenied):
            self.call(run)
        run.assert_not_called()

    def test_runtime_limit_precedes_renewed_lease(self):
        self.prepare(runtime=1)
        heartbeat(self.db, task_id="FIXTURE-001", builder_id="fixture-builder",
                  now=1059, lease_seconds=120)
        self.now = 1060
        run = Mock()
        with self.assertRaises(ExecutionDenied):
            self.call(run)
        run.assert_not_called()

    def test_runner_failure_has_terminal_error_and_charges_call(self):
        self.prepare(limit=1)
        run = Mock(side_effect=OSError("synthetic runner failure"))
        with self.assertRaises(ExecutionDenied):
            self.call(run)
        [receipt] = read_scope(self.db, self.scope)
        self.assertEqual(receipt["call"]["status"], "local_error")
        self.assertEqual(self.incomplete_calls(), 0)
        with self.assertRaises(ExecutionDenied):
            self.call(run)
        run.assert_called_once_with()

    def test_outcome_write_failure_leaves_pending_evidence_and_charges_call(self):
        self.prepare(limit=1)
        run = Mock(return_value=DOC)
        with patch("mac_companion.d004_execution.finish_call", side_effect=sqlite3.OperationalError):
            with self.assertRaises(ExecutionDenied):
                self.call(run)
        self.assertEqual(self.incomplete_calls(), 1)
        with self.assertRaises(OSError):
            read_scope(self.db, self.scope)
        with self.assertRaises(ExecutionDenied):
            self.call(run)
        run.assert_called_once_with()

    def test_admission_store_failure_never_starts_runner(self):
        self.prepare()
        run = Mock()
        with patch("mac_companion.d004_execution.reserve_call", side_effect=sqlite3.OperationalError):
            with self.assertRaisesRegex(ExecutionDenied, "D004_CALL_NOT_ADMITTED"):
                self.call(run)
        run.assert_not_called()

    def test_deadline_crossed_inside_reservation_rolls_back_row(self):
        self.prepare(expiry=1050)
        self.guard = ExecutionGuard(self.db, self.guard.task_id, 1,
                                    clock=Mock(side_effect=[1049, 1049, 1050]))
        run = Mock()
        with self.assertRaisesRegex(ExecutionDenied, "D004_CALL_NOT_ADMITTED"):
            self.call(run)
        run.assert_not_called()
        self.assertEqual(read_scope(self.db, self.scope), [])

    def test_old_receipt_store_cannot_satisfy_guarded_reader(self):
        self.prepare()
        old = self.db.with_name("old-receipts.db")
        with closing(sqlite3.connect(old)) as db:
            db.execute("CREATE TABLE tool_receipts (call_id TEXT, scope TEXT, receipt TEXT)")
        old.chmod(0o600)
        with self.assertRaises(OSError):
            read_scope(old, self.scope)
