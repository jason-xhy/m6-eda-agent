"""Independent synthetic delivery, A IPC and immutable result publication."""
import asyncio
import hashlib
import importlib.util
import json
import socket
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from unittest.mock import Mock, patch

from mac_companion.d004_codes import CALL_NOT_ADMITTED, OUTCOME_UNAVAILABLE, WIRE_REFUSALS
from mac_companion.d004_execution import ExecutionDenied
from mac_companion.d004_fixture_executor import serve_fixture_execution
from mac_companion.d004_fixture_ipc import FixtureIPCError, request_execution
from mac_companion.d004_owner import D004AttemptOwner
from mac_companion.supervisor import SupervisorError, cancel_task, get_task, task_events
from mac_orchestrator.chat_web import ChatWeb
from mac_orchestrator.receipt_scope import attempt_scope, digest
from mac_orchestrator.result_contract import DeliveredResultObservation
from mac_orchestrator.result_outbox import load_result
from mac_orchestrator.result_policy import ResultPolicy
from mac_orchestrator.session_delivery import bootstrap_receipt
from tests.blackbox import test_b_runtime_result
from tests.d004_execution_fixture import ARGS, DOC
from tests.d004_policy_fixture import TOOL, proposal, sign_fixture, verify_fixture


def wire_bytes(value):
    """Build fixture bytes outside the implementation's serializer."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def hash_bytes(value):
    return hashlib.sha256(value).hexdigest()


class EquivalentResultTests(unittest.TestCase):
    limit = 2

    def setUp(self):
        runtime = test_b_runtime_result.BRuntimeResultTests()
        self.runtime = runtime
        self.addCleanup(runtime.doCleanups)
        runtime.setUp()
        runtime.inbox.return_value = [test_b_runtime_result.observation(runtime.task_id, limit=self.limit)]
        runtime.submit.side_effect = self.deliver
        self.assertEqual(runtime.dispatch(enabled=True)["status"], "delivered")
        self.scope = attempt_scope(self.binding["task_id"], self.binding["attempt"],
                                   self.binding["manifest_sha256"], self.binding["source_commit_sha"])
        self.owner = D004AttemptOwner(runtime.tasks, runtime.task_id, 1, clock=lambda: runtime.now)
        self.snapshot = Mock(side_effect=self.owner.snapshot)
        self.reader = Mock(return_value=None)
        self.lookup = Mock(return_value=None)
        self.verify = Mock(side_effect=verify_fixture)
        self.policy = ResultPolicy(self.lookup, self.verify, self.reader, self.snapshot, proof_version="3")

    def deliver(self, **request):
        runtime = self.runtime
        ack = runtime.verified_send(**request)
        self.binding = {
            "task_id": request["task_id"], "attempt": request["attempt"],
            "session_ref": ack["session_ref"], "message_id": ack["message_id"],
            "delivery_attempt": 1, "manifest_sha256": request["manifest_sha256"],
            "source_commit_sha": request["source_commit_sha"],
            "prompt_sha256": hash_bytes(request["prompt"].encode()),
            "bootstrap_receipt": bootstrap_receipt(ack["session_ref"], ack["message_id"],
                                                   ack["prompt_sha256"]),
        }
        self.delivery_id = hash_bytes(b"fixture transport event for the only send")
        (runtime.root / "receiver-prompt.txt").write_bytes(request["prompt"].encode())
        return ack

    def execute(self, scope, tool, parameters):
        if scope != self.scope:
            raise ExecutionDenied(CALL_NOT_ADMITTED)
        server, client = socket.socketpair()
        with server, client, ThreadPoolExecutor() as pool:
            worker = pool.submit(serve_fixture_execution, server, self.owner, self.scope)
            try:
                return request_execution(client, tool, parameters)
            except FixtureIPCError as exc:
                code = str(exc)
                raise ExecutionDenied(code if code in WIRE_REFUSALS else OUTCOME_UNAVAILABLE) from exc
            finally:
                worker.result(timeout=10)

    def invoke(self):
        result = self.execute(self.scope, TOOL, ARGS)
        receipt = result.pop("d004_receipt")
        return receipt, result

    def companion_entry(self):
        from mac_companion import mcp_server

        with patch.object(mcp_server.MCPServer, "run", autospec=True) as run:
            mcp_server.main(["--d004"], execute_d004=self.execute)
        run.assert_called_once()
        args, kwargs = run.call_args
        self.assertEqual((kwargs["host"], kwargs["streamable_http_path"]), ("127.0.0.1", "/mcp"))
        self.assertEqual(kwargs["transport"], "streamable-http")
        return args[0]

    @staticmethod
    def call_companion(server, scope, arguments=ARGS, tool=TOOL):
        from mcp import Client

        async def call():
            async with Client(server, raise_exceptions=False) as client:
                return await client.call_tool(tool, dict(arguments, d004_scope=scope))

        return asyncio.run(call())

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional MCP SDK not installed")
    def test_companion_entry_delivers_b_attempt_and_independently_collects_at_limit(self):
        server = self.companion_entry()
        for tool, scope, arguments in (
            (TOOL, "0" * 64, ARGS),
            ("companion.health", self.scope, {}),
        ):
            refused = self.call_companion(server, scope, arguments, tool)
            self.assertTrue(refused.is_error)
            self.assertEqual(refused.content[0].text, CALL_NOT_ADMITTED)
        self.assertEqual(self.owner.read_receipts(self.scope), [])

        receiver_result = self.runtime.root / "receiver-result.json"
        delivered_prompt = (self.runtime.root / "receiver-prompt.txt").read_text()
        transmitted_scope = delivered_prompt.split("Pass d004_scope=", 1)[1].split(" ", 1)[0]
        self.assertEqual(transmitted_scope, self.scope)
        received = []
        for arguments in (ARGS, dict(ARGS, method_name="read")):
            answer = self.call_companion(server, transmitted_scope, arguments)
            self.assertFalse(answer.is_error)
            body = json.loads(answer.content[0].text)
            self.assertEqual(body, answer.structured_content)
            received.append(body)
        receiver_result.write_bytes(wire_bytes(received))
        refused = self.call_companion(server, self.scope)
        self.assertTrue(refused.is_error)
        self.assertEqual(refused.content[0].text, CALL_NOT_ADMITTED)
        self.assertEqual(len(self.owner.read_receipts(self.scope)), self.limit)
        self.owner.seal(self.scope)

        def accepted_results(records):
            return tuple((record["d004_receipt"], {key: value for key, value in record.items()
                         if key != "d004_receipt"}) for record in records)

        def receiver_read(binding, deadline):
            prompt = (self.runtime.root / "receiver-prompt.txt").read_bytes()
            self.assertEqual(hash_bytes(prompt), binding["prompt_sha256"])
            self.assertEqual(deadline, 1061)
            return DeliveredResultObservation(
                deepcopy(self.binding), self.delivery_id,
                accepted_results(json.loads(receiver_result.read_bytes())), (),
            )

        wire, _ = self.arrange(accepted_results(received))
        self.reader.side_effect = lambda binding, deadline: None
        self.assert_held("pending")
        self.reader.side_effect = receiver_read
        changed = deepcopy(received)
        changed[0]["stdout_redacted"] = "changed after receiver recorded the result"
        receiver_result.write_bytes(wire_bytes(changed))
        self.assert_held()
        receiver_result.write_bytes(wire_bytes(received))
        self.assertEqual(self.collect()["status"], "captured")
        saved = load_result(self.runtime.outbox, task_id=self.runtime.task_id, attempt=1)
        self.assertEqual(saved.wire, wire)
        self.assertEqual(len(json.loads(saved.wire)["calls"]), self.limit)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional MCP SDK not installed")
    def test_companion_entry_rejects_after_a_cancels_with_budget_remaining(self):
        server = self.companion_entry()
        accepted = self.call_companion(server, self.scope)
        self.assertFalse(accepted.is_error)
        receipts = self.owner.read_receipts(self.scope)
        self.assertEqual(receipts, [json.loads(accepted.content[0].text)["d004_receipt"]])
        self.assertLess(len(receipts), self.limit)
        with self.assertRaises(SupervisorError):
            cancel_task(self.runtime.tasks, task_id=self.runtime.task_id, actor_id="fixture-canceller",
                        expected_running_attempt=2, now=self.runtime.now)
        self.assertEqual(get_task(self.runtime.tasks, self.runtime.task_id)["status"], "running")
        cancel_task(self.runtime.tasks, task_id=self.runtime.task_id, actor_id="fixture-canceller",
                    expected_running_attempt=1, now=self.runtime.now)
        self.assertEqual(get_task(self.runtime.tasks, self.runtime.task_id)["status"], "cancelled")
        events = task_events(self.runtime.tasks, self.runtime.task_id)
        self.assertEqual((events[-1]["event_type"], events[-1]["details"]), ("cancelled", {"attempt": 1}))

        rejected = self.call_companion(server, self.scope, dict(ARGS, method_name="read"))
        self.assertTrue(rejected.is_error)
        self.assertEqual(rejected.content[0].text, CALL_NOT_ADMITTED)
        self.assertEqual(self.owner.read_receipts(self.scope), receipts)
        self.assertEqual(receipts[0]["call"]["status"], "success")

    def arrange(self, pairs, *, extras=(), isolated=(), independent=True):
        calls = [dict(receipt["call"], result_sha256=hash_bytes(wire_bytes(body)))
                 for receipt, body in pairs]
        calls.sort(key=lambda call: call["call_id_sha256"])
        wire = wire_bytes({"schema_version": "4", "binding": self.binding,
                           "delivery_id_sha256": self.delivery_id, "calls": calls})
        claims = {
            "schema_version": "3",
            "pre_send": {"binding": deepcopy(self.binding), "allowed_tools": [TOOL],
                         "max_tool_calls": self.limit, "execution_boundary": True,
                         "limits_and_cancellation": True},
            "post_run": {"delivery_id_sha256": self.delivery_id,
                         "result_sha256": hash_bytes(wire), "result_independent": independent,
                         "isolated_operations_sha256": digest(sorted(isolated))},
        }
        self.lookup.return_value = (wire, sign_fixture(claims))
        self.reader.return_value = DeliveredResultObservation(
            deepcopy(self.binding), self.delivery_id, tuple(deepcopy(pairs)), extras)
        return wire, claims

    def collect(self, policy=None):
        return self.runtime.collect(enabled=True, policy=self.policy if policy is None else policy,
                                    read_chat=self.reader, read_mac=self.snapshot)

    def publish(self, **options):
        return self.runtime.publish(enabled=True, verify_policy=self.verify, **options)

    def assert_held(self, status="blocked"):
        self.assertEqual(self.collect()["status"], status)
        self.assertEqual(self.publish()["status"], "not_found")
        self.runtime.read.assert_not_called()
        self.runtime.create.assert_not_called()

    def test_sealed_execution_publish_and_retry_are_bound_to_exact_bytes(self):
        pairs = [self.invoke(), self.invoke()]
        pairs.sort(key=lambda pair: pair[0]["call"]["call_id_sha256"], reverse=True)
        wire, _ = self.arrange(pairs)
        self.assert_held("pending")
        self.owner.seal(self.scope)
        captured = self.collect()
        self.assertEqual(captured["status"], "captured")
        self.assertEqual(captured["result_sha256"], hash_bytes(wire))
        self.assertEqual(len(json.loads(wire)["calls"]), 2)
        self.assertNotIn(pairs[0][1]["stdout_redacted"].encode(), wire)
        self.snapshot.reset_mock(side_effect=True)
        self.reader.reset_mock(side_effect=True)
        self.lookup.reset_mock()
        self.runtime.now = 1100
        self.assertEqual(self.collect(replace(self.policy, proof_version="2"))["status"], "already_captured")
        self.lookup.assert_not_called()
        self.snapshot.assert_not_called()
        self.reader.assert_not_called()

        self.runtime.read.side_effect = TimeoutError
        self.assertEqual(self.publish()["status"], "retry")
        self.runtime.create.assert_not_called()
        self.runtime.read.side_effect = self.runtime.remote.get
        self.assertEqual(self.publish()["status"], "published")
        self.assertEqual(self.publish()["status"], "already_published")
        self.runtime.create.assert_called_once_with(
            f"outbox/b/{self.runtime.task_id}/attempt-1.json", wire)
        self.assertEqual(get_task(self.runtime.tasks, self.runtime.task_id)["status"], "running")

    def test_sealed_but_draining_yields_pending(self):
        reserved = self.owner.reserve(self.scope, TOOL, ARGS)
        self.owner.seal(self.scope)
        # A complete delivery observation exists, but A has not durably finished.
        call = dict(reserved, status=DOC["status"], exit_code=DOC["exit_code"],
                    stdout_sha256=DOC["stdout_sha256"])
        receipt = {"schema_version": "1", "scope": self.scope, "call": call}
        self.arrange([(receipt, DOC)])
        self.assert_held("pending")
        self.owner.finish(self.scope, reserved, DOC)
        self.assertEqual(self.collect()["status"], "captured")

    def test_absent_delivery_or_proof_and_missing_snapshot_hold(self):
        self.assert_held()
        pair = self.invoke()
        self.arrange([pair])
        observed = self.reader.return_value
        self.reader.return_value = None
        self.assert_held("pending")
        self.snapshot.assert_not_called()
        self.reader.return_value = observed
        self.owner.seal(self.scope)
        self.snapshot.side_effect = OSError
        self.assert_held()

    def test_mismatched_delivery_and_replayed_receipt_are_rejected(self):
        receipt, body = self.invoke()
        self.owner.seal(self.scope)
        self.arrange([(receipt, body)])
        original = self.reader.return_value
        for field, value in (("task_id", "OTHER-001"), ("attempt", 2), ("attempt", True),
                             ("delivery_attempt", 2), ("message_id", "another-message"),
                             ("session_ref", "another-conversation"), ("prompt_sha256", "0" * 64)):
            with self.subTest(field=field, value=value):
                self.reader.return_value = replace(original, binding=dict(original.binding, **{field: value}))
                self.assert_held()
        self.reader.return_value = replace(original, delivery_id_sha256="0" * 64)
        self.assert_held()
        old_scope = attempt_scope(self.binding["task_id"], 2, self.binding["manifest_sha256"],
                                  self.binding["source_commit_sha"])
        self.reader.return_value = replace(original, outcomes=((dict(receipt, scope=old_scope), body),))
        self.assert_held()

    def test_complete_object_and_admission_set_must_match(self):
        receipt, body = self.invoke()
        self.owner.seal(self.scope)
        cases = [
            (),
            ((receipt, dict(body, stdout_redacted="changed complete object")),),
            ((dict(receipt, call=dict(receipt["call"], parameters_sha256="0" * 64)), body),),
            ((receipt, body), (receipt, body)),
        ]
        self.arrange([(receipt, body)])
        original = self.reader.return_value
        for records in cases:
            with self.subTest(records=len(records)):
                self.reader.return_value = replace(original, outcomes=records)
                self.assert_held()
        self.reader.return_value = original
        self.snapshot.side_effect = None
        self.snapshot.return_value = []
        self.assert_held()

    def test_authenticated_proposal_with_other_complete_result_does_not_commit(self):
        receipt, body = self.invoke()
        self.owner.seal(self.scope)
        self.arrange([(receipt, body)])
        observation = self.reader.return_value
        self.arrange([(receipt, dict(body, stdout_redacted="wrong proposed object"))])
        self.reader.return_value = observation
        self.assert_held()
        self.snapshot.assert_called_once_with(self.scope)

    def test_additional_operations_require_isolation_and_result_independence(self):
        pair = self.invoke()
        self.owner.seal(self.scope)
        # This deterministic operation uses only fixture literals, has no route
        # to protected resources, and its output is absent from arrange's wire.
        additional_output = sum((13, 17))
        self.assertEqual(additional_output, 30)
        operation = digest(["isolated-fixture", "event-1"])
        baseline, _ = self.arrange([pair])
        self.arrange([pair], extras=(operation,))
        self.assert_held()
        self.arrange([pair], extras=(operation,), isolated=(operation,), independent=False)
        self.assert_held()
        wire, _ = self.arrange([pair], extras=(operation,), isolated=(operation,))
        self.assertEqual(wire, baseline)
        self.assertEqual(self.collect()["status"], "captured")
        self.assertEqual(self.publish()["status"], "published")
        self.assertEqual(list(self.runtime.remote.values()), [baseline])

    def test_pre_publish_reverifies_proof_and_conflicts_do_not_overwrite(self):
        pair = self.invoke()
        self.owner.seal(self.scope)
        wire, claims = self.arrange([pair])
        self.assertEqual(self.collect()["status"], "captured")
        path = f"outbox/b/{self.runtime.task_id}/attempt-1.json"
        self.runtime.remote[path] = wire + b" "
        self.assertEqual(self.publish()["status"], "conflict")
        self.runtime.create.assert_not_called()
        self.runtime.read.reset_mock()
        self.verify.side_effect = None
        self.verify.return_value = None
        self.assertEqual(self.collect()["status"], "blocked")
        self.assertEqual(self.publish()["status"], "blocked")
        self.runtime.read.assert_not_called()
        self.verify.side_effect = verify_fixture
        changed = json.loads(wire)
        changed["calls"][0]["result_sha256"] = "0" * 64
        changed = wire_bytes(changed)
        with sqlite3.connect(self.runtime.outbox) as db:
            db.execute("UPDATE result_outbox SET wire=?, digest=?", (changed, hash_bytes(changed)))
        self.assertEqual(self.publish()["status"], "blocked")
        self.runtime.read.assert_not_called()
        self.runtime.create.assert_not_called()
        stored = load_result(self.runtime.outbox, task_id=self.runtime.task_id, attempt=1)
        self.assertEqual(stored.proof, sign_fixture(claims))

    def test_new_capture_keeps_explicit_route_and_cancellation(self):
        pair = self.invoke()
        self.owner.seal(self.scope)
        self.arrange([pair])
        self.assertEqual(self.collect(replace(self.policy, proof_version="2"))["status"], "blocked")
        self.lookup.return_value = proposal(self.binding)
        self.assert_held()
        self.reader.assert_not_called()
        self.arrange([pair])
        cancel_task(self.runtime.tasks, task_id=self.runtime.task_id, actor_id="fixture-canceller",
                    expected_running_attempt=1, now=self.runtime.now)
        self.assert_held()
        self.reader.assert_not_called()
        chat = ChatWeb(Mock(), authorized=True, composer=None, send=None,
                       native_receipts=None, turn_complete=None, enabled=True)
        self.assertEqual(chat.submit(task_id=self.runtime.task_id, message_id="fixture", prompt="fixture",
                                     deadline=2000, attempt=1, manifest_sha256="0" * 64,
                                     source_commit_sha="0" * 40)["outcome"], "not_sent")
