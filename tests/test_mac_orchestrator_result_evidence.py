"""White-box branches for D004 result checks and durable outbox recovery."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mac_companion.supervisor import (
    SupervisorError, claim_next, create_task, fence_running_attempt, recover_expired_tasks,
)
from mac_orchestrator import result_evidence as evidence
from mac_orchestrator import result_outbox as outbox
from mac_orchestrator.registry import get_session, transition_session
from mac_orchestrator.result_contract import CompleteChatObservation
from mac_orchestrator.result_policy import ResultPolicy, verify_result
from tests.blackbox import test_b_runtime_result
from tests.d004_policy_fixture import CALL, fixture_binding, fixture_request, proposal, verify_fixture


@contextmanager
def storage_fixture_fence():
    """Isolate the outbox storage tests from F003."""
    yield lambda: None


class EvidenceVerificationTests(unittest.TestCase):
    def setUp(self):
        self.binding = fixture_binding("D004-FIXTURE-001")
        self.tools = frozenset({"companion.eda.doc_api"})
        self.call = {"call_id_sha256": "a" * 64, "parameters_sha256": "b" * 64,
                     "stdout_sha256": "c" * 64, "tool": "companion.eda.doc_api",
                     "status": "success", "exit_code": 0}

    def report(self, calls=None, **binding):
        return {"schema_version": "1", "binding": dict(self.binding, **binding),
                "calls": [self.call] if calls is None else calls}

    def test_rejects_coercion_duplicates_over_limit_and_unapproved_tools(self):
        samples = [
            self.report(attempt=True),
            self.report(delivery_attempt=1.0),
            self.report([self.call, self.call]),
            self.report([dict(self.call, tool="companion.health")]),
            self.report([dict(self.call, call_id_sha256="raw-provider-id")]),
            self.report([dict(self.call, exit_code=False)]),
            self.report([dict(self.call, status="command_failed", exit_code=0)]),
            self.report([dict(self.call, status="timeout", exit_code=0)]),
            self.report([dict(self.call, stdout_sha256=None)]),
            self.report([dict(self.call, raw_chat="must not persist")]),
            self.report([]),
        ]
        for index, sample in enumerate(samples):
            with self.subTest(index=index), self.assertRaises(evidence.EvidenceError):
                evidence._calls(sample, self.binding, self.tools, 1)
        with self.assertRaises(evidence.EvidenceError):
            evidence._calls(samples[2], self.binding, self.tools, 2)

    def test_normalizes_order_and_preserves_tool_failure(self):
        failed = dict(self.call, call_id_sha256="d" * 64,
                      status="command_failed", exit_code=2)
        calls = evidence._calls(self.report([failed, self.call]), self.binding, self.tools, 2)
        reversed_calls = evidence._calls(self.report([self.call, failed]), self.binding, self.tools, 2)
        self.assertEqual(calls, reversed_calls)
        self.assertEqual(calls["d" * 64]["status"], "command_failed")
        timed_out = dict(self.call, status="timeout", exit_code=None, stdout_sha256=None)
        self.assertEqual(evidence._calls(self.report([timed_out]), self.binding, self.tools, 1),
                         {"a" * 64: timed_out})

    def test_checks_claim_again_after_reader_and_does_not_store_changed_context(self):
        original = (self.binding, 1010, self.tools, 1, ("builder", "workspace"))
        changed = (*original[:-1], ("builder", "another-workspace"))
        paths = [Path(name) for name in ("tasks.db", "deliveries.db", "sessions.db", "outbox.db")]
        chat = Mock(return_value=CompleteChatObservation(fixture_request(self.binding), self.report()))
        mac = Mock(return_value=self.report())
        policy = ResultPolicy(lambda b: proposal(b, [self.call]), verify_fixture, chat, mac)
        with patch.object(evidence, "load_result", return_value=None), \
             patch.object(evidence, "_context", side_effect=[original, changed]), \
             patch.object(evidence, "store_result") as save:
            outcome = evidence.collect_once(*paths, task_id=self.binding["task_id"], attempt=1,
                                            enabled=True, read_chat=chat, read_mac=mac,
                                            policy=policy, clock=lambda: 1000)
        self.assertEqual(outcome["code"], "RESULT_UNVERIFIED")
        chat.assert_called_once()
        mac.assert_called_once()
        save.assert_not_called()

    def test_first_commit_serializes_public_session_transition_and_keeps_replay(self):
        for target in ("unknown", "closed"):
            with self.subTest(target=target):
                fixture = test_b_runtime_result.BRuntimeResultTests()
                self.addCleanup(fixture.doCleanups)
                fixture.setUp()
                fixture.native_chat_reader()
                connect = sqlite3.connect
                attempts = []

                def transition():
                    return transition_session(fixture.sessions, task_id=fixture.task_id,
                                              session_state=target)["session_state"]

                def load():
                    return outbox.load_result(fixture.outbox, task_id=fixture.task_id, attempt=1)

                def at_commit(action, operation, *_):
                    if action == sqlite3.SQLITE_TRANSACTION and operation == "COMMIT":
                        invisible = load() is None
                        try:
                            changed = transition()
                        except sqlite3.OperationalError as exc:
                            changed = exc.sqlite_errorcode
                        attempts.append((invisible, changed))
                    return sqlite3.SQLITE_OK

                def instrument(path, *args, **kwargs):
                    if Path(path) == fixture.sessions:
                        kwargs["timeout"] = 0
                    db = connect(path, *args, **kwargs)
                    if path == fixture.outbox:
                        db.set_authorizer(at_commit)
                    return db

                with patch.object(sqlite3, "connect", side_effect=instrument):
                    self.assertEqual(fixture.collect(enabled=True)["status"], "captured")
                self.assertEqual(attempts, [(True, sqlite3.SQLITE_BUSY)])
                self.assertEqual(get_session(fixture.sessions, fixture.task_id)["session_state"], "bound")
                saved = load()
                verify_result(saved.wire, saved.proof, task_id=fixture.task_id, attempt=1,
                              verify=verify_fixture)
                self.assertEqual(transition(), target)
                fixture.now = 1061
                self.assertEqual(recover_expired_tasks(fixture.tasks, now=fixture.now), [fixture.task_id])
                self.assertEqual(fixture.collect(enabled=True)["status"], "already_captured")
                self.assertEqual(load(), saved)
                self.assertEqual(fixture.publish(enabled=True)["status"], "published")
                self.assertEqual(list(fixture.remote.values()), [saved.wire])
                fixture.create.assert_called_once()

    def test_expiry_during_chat_read_does_not_invoke_mac_reader(self):
        context = (self.binding, 1010, self.tools, 1, ("builder", "workspace"))
        paths = [Path(name) for name in ("tasks.db", "deliveries.db", "sessions.db", "outbox.db")]
        mac = Mock()
        chat = Mock(return_value=CompleteChatObservation(fixture_request(self.binding), self.report()))
        policy = ResultPolicy(lambda b: proposal(b, [self.call]), verify_fixture, chat, mac)
        with patch.object(evidence, "load_result", return_value=None), \
             patch.object(evidence, "_context", return_value=context), \
             patch.object(evidence, "store_result") as save:
            outcome = evidence.collect_once(*paths, task_id=self.binding["task_id"], attempt=1,
                                            enabled=True, read_chat=chat, read_mac=mac, policy=policy,
                                            clock=Mock(side_effect=[1000, 1000, 1010]))
        self.assertEqual(outcome["code"], "RESULT_UNVERIFIED")
        chat.assert_called_once()
        mac.assert_not_called()
        save.assert_not_called()


class ImmutableOutboxTests(unittest.TestCase):
    task_id = "D004-FIXTURE-001"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "outbox.db"
        self.wire, self.proof = proposal(fixture_binding(self.task_id))

    def save(self, wire=None):
        return outbox.store_result(self.path, task_id=self.task_id, attempt=1,
                                   wire=self.wire if wire is None else wire, proof=self.proof,
                                   write_fence=storage_fixture_fence)

    def publish(self, read, create, attempt=1):
        return outbox.publish_once(self.path, task_id=self.task_id, attempt=attempt,
                                   enabled=True, verify_policy=verify_fixture, read=read, create=create)

    def test_concurrent_capture_is_idempotent_and_conflicting_bytes_are_rejected(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            writes = list(pool.map(lambda _: self.save(), range(4)))
        self.assertEqual(sum(created for created, _ in writes), 1)
        with self.assertRaises(outbox.OutboxError):
            self.save(b"another result")
        saved = outbox.load_result(self.path, task_id=self.task_id, attempt=1)
        self.assertEqual((saved.wire, saved.proof), (self.wire, self.proof))
        with self.assertRaises(outbox.OutboxError):
            outbox.store_result(self.path, task_id=self.task_id, attempt=1,
                                wire=self.wire, proof=b"different proof")

    def test_proof_insert_failure_rolls_back_new_result_bytes(self):
        self.save()
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TRIGGER reject_proof BEFORE INSERT ON result_policy_proof
                          BEGIN SELECT RAISE(ABORT, 'fixture rejects proof'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "fixture rejects proof"):
            outbox.store_result(self.path, task_id=self.task_id, attempt=2,
                                wire=self.wire, proof=self.proof, write_fence=storage_fixture_fence)
        self.assertIsNone(outbox.load_result(self.path, task_id=self.task_id, attempt=2))
        self.assertEqual(outbox.load_result(self.path, task_id=self.task_id, attempt=1).proof,
                         self.proof)

    def test_fenced_commit_excludes_competing_writer_and_rechecks_deadline(self):
        tasks = self.path.with_name("tasks.db")
        create_task(tasks, task_id=self.task_id, project_id="fixture", kind="validation",
                    title="Fixture", objective="Exercise the write fence",
                    acceptance_criteria=["Fence commit"], now=99)
        claim = claim_next(tasks, builder_id="builder", workspace_id="workspace",
                           now=100, lease_seconds=30)
        clock = Mock(side_effect=[110, 130])

        def sample_clock():
            with closing(sqlite3.connect(tasks, timeout=0)) as competing:
                with self.assertRaisesRegex(sqlite3.OperationalError, "database is locked"):
                    competing.execute("BEGIN IMMEDIATE")
            return clock()

        def fence():
            return fence_running_attempt(tasks, task_id=self.task_id, attempt=1,
                                         builder_id="builder", workspace_id="workspace",
                                         lease_until=claim["lease_until"], clock=sample_clock)

        with self.assertRaisesRegex(SupervisorError, "expired before local commit"):
            outbox.store_result(self.path, task_id=self.task_id, attempt=1,
                                wire=self.wire, proof=self.proof, write_fence=fence)
        self.assertEqual(clock.call_count, 2)
        self.assertIsNone(outbox.load_result(self.path, task_id=self.task_id, attempt=1))
        self.assertEqual(recover_expired_tasks(tasks, now=130), [self.task_id])

    def test_first_proved_write_requires_fence(self):
        with self.assertRaisesRegex(outbox.OutboxError, "requires a running attempt fence"):
            outbox.store_result(self.path, task_id=self.task_id, attempt=1,
                                wire=self.wire, proof=self.proof)
        self.assertIsNone(outbox.load_result(self.path, task_id=self.task_id, attempt=1))

    def test_first_write_can_retry_after_interruption_before_schema_commit(self):
        self.path.touch(mode=0o600)
        read, create = Mock(), Mock()
        self.assertEqual(self.publish(read, create)["status"], "not_found")
        read.assert_not_called()
        create.assert_not_called()
        self.assertTrue(self.save()[0])
        self.assertEqual(outbox.load_result(self.path, task_id=self.task_id, attempt=1).proof,
                         self.proof)

    def test_byte_identical_unproven_row_cannot_be_backfilled(self):
        outbox.store_result(self.path, task_id=self.task_id, attempt=1, wire=self.wire)
        snapshot = self.path.read_bytes()
        with self.assertRaises(outbox.OutboxError):
            self.save()
        self.assertEqual(self.path.read_bytes(), snapshot)
        read, create = Mock(return_value=self.wire), Mock()
        self.assertEqual(self.publish(read, create)["code"], "RESULT_UNVERIFIED")
        read.assert_not_called()
        create.assert_not_called()

    def test_self_consistent_replacement_bytes_fail_proof_before_transport(self):
        self.save()
        replacement, _ = proposal(fixture_binding(self.task_id),
                                  [dict(CALL, stdout_sha256="7" * 64)])
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE result_outbox SET wire=?, digest=?",
                       (replacement, hashlib.sha256(replacement).hexdigest()))
        read, create = Mock(return_value=replacement), Mock()
        self.assertEqual(self.publish(read, create)["code"], "RESULT_UNVERIFIED")
        read.assert_not_called()
        create.assert_not_called()

    def test_invalid_stored_proof_never_reaches_identical_remote(self):
        self.save()
        binding = fixture_binding(self.task_id)
        cases = {
            "wrong version": proposal(binding, schema_version="9")[1],
            "wrong task": proposal(dict(binding, task_id="OTHER-001"))[1],
            "wrong attempt": proposal(dict(binding, attempt=2))[1],
            "wrong session": proposal(dict(binding, session_ref="different-chat"))[1],
            "wrong digest": proposal(binding, result_sha256="0" * 64)[1],
            "unknown authority": b"unverified",
        }
        for case, proof in cases.items():
            with self.subTest(case=case):
                with sqlite3.connect(self.path) as db:
                    db.execute("UPDATE result_policy_proof SET proof=?", (proof,))
                snapshot = self.path.read_bytes()
                read, create = Mock(return_value=self.wire), Mock()
                self.assertEqual(self.publish(read, create)["code"], "RESULT_UNVERIFIED")
                read.assert_not_called()
                create.assert_not_called()
                self.assertEqual(self.path.read_bytes(), snapshot)

    def test_lost_create_ack_is_confirmed_by_readback(self):
        self.save()
        read = Mock(side_effect=[None, self.wire])
        create = Mock(side_effect=TimeoutError)
        self.assertEqual(self.publish(read, create)["status"], "published")
        create.assert_called_once_with(f"outbox/b/{self.task_id}/attempt-1.json", self.wire)

    def test_mismatched_remote_result_is_never_replaced(self):
        self.save()
        create = Mock()
        self.assertEqual(self.publish(Mock(return_value=b"different"), create)["status"], "conflict")
        create.assert_not_called()
        self.assertEqual(self.publish(Mock(side_effect=[None, b"racing writer"]), create)["status"],
                         "conflict")
        create.assert_called_once()

    def test_ambiguity_before_create_has_no_write_and_bad_attempt_has_no_read(self):
        self.save()
        read, create = Mock(side_effect=TimeoutError), Mock()
        self.assertEqual(self.publish(read, create)["status"], "retry")
        create.assert_not_called()
        read.reset_mock()
        self.assertEqual(self.publish(read, create, attempt=True)["status"], "blocked")
        self.assertEqual(self.publish(read, create, attempt=2)["status"], "not_found")
        read.assert_not_called()

    def test_corrupt_saved_result_never_reaches_transport(self):
        self.save()
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE result_outbox SET wire=?", (b"tampered",))
        read, create = Mock(), Mock()
        self.assertEqual(self.publish(read, create)["code"], "LOCAL_OUTBOX_UNAVAILABLE")
        read.assert_not_called()
        create.assert_not_called()
