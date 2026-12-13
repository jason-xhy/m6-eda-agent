"""D004 IPC state, fault and concurrency coverage with a private synthetic ledger."""
import json
import socket
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from mac_companion.d004_fixture_executor import _execute_fixture, serve_fixture_execution
from mac_companion.d004_fixture_ipc import (
    FixtureIPCError, REQUEST_BYTES, RESPONSE_BYTES, read_frame, request_execution,
)
from mac_companion.d004_owner import D004AttemptOwner
from mac_companion.d004_receipts import read_scope
from mac_companion.supervisor import (
    claim_next, get_task, reconcile_interrupted, recover_expired_tasks, cancel_task,
)
from mac_orchestrator.receipt_scope import attempt_scope, digest
from tests.d004_execution_fixture import ARGS, active_task


TOOL = "companion.eda.doc_api"
HEALTH = "companion.health"


class FixtureExecutorTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "tasks.sqlite3"
        self.binding, self.scope = active_task(self.db, limit=1)
        self.now = 1000
        self.owner = self.bound_owner()
        pool = ThreadPoolExecutor()
        self.addCleanup(pool.shutdown)
        self.pool = pool

    def bound_owner(self, attempt=1):
        return D004AttemptOwner(self.db, self.binding["task_id"], attempt, clock=lambda: self.now)

    def pipe(self, owner=None, scope=None):
        server, client = socket.socketpair()
        self.addCleanup(client.close)
        task = self.pool.submit(serve_fixture_execution, server,
                                owner or self.owner, scope or self.scope)
        return client, task

    def execute(self, tool=TOOL, args=ARGS, *, owner=None, scope=None):
        client, server = self.pipe(owner, scope)
        try:
            return request_execution(client, tool, args)
        finally:
            server.result(timeout=10)

    def cancel(self):
        cancel_task(self.db, task_id=self.binding["task_id"], actor_id="local-operator",
                    expected_running_attempt=1, now=self.now)

    def test_wrong_envelope_or_admin_route_preserves_only_slot(self):
        base = {"version": "1", "tool": TOOL, "parameters": ARGS}
        requests = {
            "version": json.dumps({**base, "version": 1}).encode(),
            "cancel": json.dumps({**base, "tool": "cancel"}).encode(),
            "seal": json.dumps({**base, "tool": "seal"}).encode(),
            "snapshot": json.dumps({**base, "tool": "snapshot"}).encode(),
            "finish": json.dumps({**base, "tool": "finish"}).encode(),
            "scope": json.dumps({**base, "scope": self.scope}).encode(),
            "submitted result": json.dumps({**base, "result": {"status": "success"}}).encode(),
            "duplicate": b'{"version":"1",' + json.dumps(base).encode()[1:],
            "trailing frame": json.dumps(base).encode() * 2,
            "non JSON": b"\xff",
            "nonfinite": b'{"version":NaN}',
            "too deep": b"[" * 1500 + b"]" * 1500,
            "oversize": b" " * (REQUEST_BYTES + 1),
        }
        for name, raw in requests.items():
            with self.subTest(name=name):
                client, server = self.pipe()
                with client:
                    client.sendall(raw)
                    if name == "oversize":
                        # The byte limit rejects before EOF. Require the response
                        # and close before the five-second request read deadline.
                        server.result(timeout=2)
                    else:
                        client.shutdown(socket.SHUT_WR)
                    self.assertEqual(read_frame(client, RESPONSE_BYTES),
                                     {"version": "1", "error": "D004_INVALID_REQUEST"})
                server.result(timeout=10)
        self.assertIsNone(self.owner.snapshot(self.scope))
        self.assertEqual(read_scope(self.db, self.scope), [])
        self.assertEqual(self.execute()["status"], "success")

    def test_owner_checks_allowed_tool_and_operation_parameters(self):
        with self.assertRaisesRegex(FixtureIPCError, "^D004_CALL_NOT_ADMITTED$"):
            self.execute(HEALTH, {})
        for args in ({"class_name": "../Fixture"}, {}, {"class_name": "Fixture", "command": "x"}):
            with self.subTest(args=args):
                with self.assertRaisesRegex(FixtureIPCError, "^D004_INVALID_REQUEST$"):
                    self.execute(args=args)
        self.assertEqual(read_scope(self.db, self.scope), [])
        self.assertEqual(self.execute(args={"class_name": "Fixture", "method_name": "Read"})
                         ["stdout_redacted"], "Synthetic documentation for Fixture.Read")

    def test_incomplete_transport_expires_without_admission(self):
        with patch("mac_companion.d004_fixture_ipc.TIMEOUT", 0.25):
            client, server = self.pipe()
            with client:
                client.sendall(json.dumps({"version": "1", "tool": TOOL, "parameters": ARGS}).encode())
                self.assertEqual(server.result(timeout=5), None)
                self.assertEqual(read_frame(client, RESPONSE_BYTES),
                                 {"version": "1", "error": "D004_INVALID_REQUEST"})
        self.assertEqual(read_scope(self.db, self.scope), [])
        self.assertEqual(self.execute()["status"], "success")

    def test_last_slot_and_seal_drain_retain_exact_owner_digest(self):
        started, release = Event(), Event()

        def blocked(tool, args):
            started.set()
            if not release.wait(10):
                raise AssertionError("synthetic runner did not resume")
            return _execute_fixture(tool, args)

        with patch("mac_companion.d004_fixture_executor._execute_fixture", side_effect=blocked) as run:
            pending = self.pool.submit(self.execute)
            try:
                self.assertTrue(started.wait(10))
                with self.assertRaisesRegex(FixtureIPCError, "^D004_CALL_NOT_ADMITTED$"):
                    self.execute()
                self.owner.seal(self.scope)
                self.assertIsNone(self.owner.snapshot(self.scope))
                with self.assertRaisesRegex(FixtureIPCError, "^D004_CALL_NOT_ADMITTED$"):
                    self.execute()
            finally:
                release.set()
            result = pending.result(timeout=10)
            run.assert_called_once_with(TOOL, ARGS)
        receipt = result.pop("d004_receipt")
        self.assertEqual(self.owner.snapshot(self.scope), [(receipt, digest(result))])

    def test_cancellation_first_rejects_without_running(self):
        self.cancel()
        with patch("mac_companion.d004_fixture_executor._execute_fixture") as run:
            with self.assertRaisesRegex(FixtureIPCError, "^D004_CALL_NOT_ADMITTED$"):
                self.execute()
            run.assert_not_called()
        self.assertEqual(read_scope(self.db, self.scope), [])
        with self.assertRaises(ValueError):
            self.owner.seal(self.scope)

    def test_admission_first_can_persist_after_cancellation(self):
        def run(tool, args):
            self.cancel()
            return _execute_fixture(tool, args)

        with patch("mac_companion.d004_fixture_executor._execute_fixture", side_effect=run):
            result = self.execute()
        receipt = result.pop("d004_receipt")
        self.assertEqual(read_scope(self.db, self.scope), [receipt])
        self.assertEqual(receipt["call"]["status"], "success")
        self.assertIsNone(self.owner.snapshot(self.scope))
        with self.assertRaisesRegex(FixtureIPCError, "^D004_CALL_NOT_ADMITTED$"):
            self.execute()

    def test_old_channel_cannot_spend_next_attempts_budget(self):
        self.owner.seal(self.scope)
        old_channel, old_server = self.pipe()
        self.now = 1120
        task_id = self.binding["task_id"]
        recover_expired_tasks(self.db, now=self.now)
        task = reconcile_interrupted(self.db, task_id=task_id, actor_id="local-operator",
                                     decision="resume", now=self.now)
        claim_next(self.db, builder_id="fixture-builder", workspace_id="fixture-workspace",
                   target_task_id=task_id, expected_payload_sha256=task["payload_sha256"],
                   expected_attempt_count=1, now=self.now, lease_seconds=60)
        new_scope = attempt_scope(**dict(self.binding, attempt=2))
        new_owner = self.bound_owner(attempt=2)
        with self.assertRaisesRegex(FixtureIPCError, "^D004_CALL_NOT_ADMITTED$"):
            request_execution(old_channel, TOOL, ARGS)
        old_server.result(timeout=10)
        self.assertEqual(self.owner.snapshot(self.scope), [])
        self.assertIsNone(new_owner.snapshot(new_scope))
        self.assertEqual(self.execute(owner=new_owner, scope=new_scope)["d004_receipt"]["scope"],
                         new_scope)

    def test_snapshot_rejects_wrong_scope_and_future_binding(self):
        self.owner.seal(self.scope)
        future_scope = attempt_scope(**dict(self.binding, attempt=2))
        with self.assertRaisesRegex(ValueError, "scope"):
            self.owner.snapshot(future_scope)
        with self.assertRaisesRegex(ValueError, "has not been claimed"):
            self.bound_owner(attempt=2).snapshot(future_scope)
        self.assertEqual(self.owner.snapshot(self.scope), [])

    def test_lost_database_is_not_created_by_snapshot(self):
        self.db.unlink()
        with self.assertRaises(sqlite3.OperationalError):
            self.owner.snapshot(self.scope)
        self.assertFalse(self.db.exists())

    def test_sealed_without_admissions_is_a_fault_for_sealed_reader(self):
        self.assertIsNone(self.owner.snapshot(self.scope))
        self.owner.seal(self.scope)
        self.assertEqual(self.owner.snapshot(self.scope), [])
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("DROP TABLE d004_admissions")
        with self.assertRaisesRegex(OSError, "no admission ledger"):
            self.owner.snapshot(self.scope)
        self.assertEqual(read_scope(self.db, self.scope), [])

    def test_runner_failure_is_terminal_and_consumes_slot(self):
        with patch("mac_companion.d004_fixture_executor._execute_fixture", side_effect=OSError):
            with self.assertRaisesRegex(FixtureIPCError, "^D004_TOOL_FAILED$"):
                self.execute()
        self.owner.seal(self.scope)
        [(receipt, sha)] = self.owner.snapshot(self.scope)
        self.assertEqual(receipt["call"]["status"], "local_error")
        self.assertIsNone(sha)

    def test_outcome_store_failure_stays_pending_and_consumes_slot(self):
        with patch("mac_companion.d004_owner.finish_call", side_effect=sqlite3.OperationalError):
            with self.assertRaisesRegex(FixtureIPCError, "^D004_OUTCOME_UNAVAILABLE$"):
                self.execute()
        with self.assertRaisesRegex(FixtureIPCError, "^D004_CALL_NOT_ADMITTED$"):
            self.execute()
        self.owner.seal(self.scope)
        self.assertIsNone(self.owner.snapshot(self.scope))

    def test_disconnect_after_request_cannot_undo_durable_outcome(self):
        client, server = self.pipe()
        with client:
            client.sendall(json.dumps({"version": "1", "tool": TOOL, "parameters": ARGS}).encode())
            client.shutdown(socket.SHUT_WR)
        with self.assertRaises(OSError):
            server.result(timeout=10)
        with self.assertRaisesRegex(FixtureIPCError, "^D004_CALL_NOT_ADMITTED$"):
            self.execute()
        self.owner.seal(self.scope)
        [(receipt, sha)] = self.owner.snapshot(self.scope)
        self.assertEqual(receipt["call"]["status"], "success")
        self.assertEqual(sha, digest(_execute_fixture(TOOL, ARGS)))

    def test_client_sees_broken_transport_as_unknown_outcome(self):
        server, client = socket.socketpair()
        server.close()
        with self.assertRaisesRegex(FixtureIPCError, "^D004_IPC_UNAVAILABLE$"):
            request_execution(client, TOOL, ARGS)
        self.assertEqual(read_scope(self.db, self.scope), [])
        self.assertEqual(get_task(self.db, self.binding["task_id"])["status"], "running")
