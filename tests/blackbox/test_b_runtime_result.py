"""D004 entry-to-outbox contract with disposable stores and explicit fixtures."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from mac_companion.d004_execution import ExecutionGuard
from mac_companion.d004_owner import D004AttemptOwner
from mac_orchestrator.chat_native import ChatConversationReader
from mac_orchestrator.chat_web import ChatWeb, MacReceiptReader
from mac_orchestrator.github_outbox import PrivateGitHubOutbox
from mac_orchestrator.receipt_scope import attempt_scope
from mac_orchestrator.result_contract import CompleteChatObservation
from tests.d004_adapter_fixture import APP, BRANCH, CHAT_ID, EXCHANGE, REPO, GitHub, Page, native_turn
from tests.d004_policy_fixture import CALL, TOOL, fixture_request, proposal, verify_fixture

from mac_companion.supervisor import get_task, recover_expired_tasks
from mac_orchestrator.chat_dispatch import bootstrap_message
from mac_orchestrator.b_runtime import dispatch_once
from mac_orchestrator.github_inbox import PendingTask
from mac_orchestrator.result_evidence import collect_once
from mac_orchestrator.registry import get_session, transition_session
from mac_orchestrator.result_outbox import load_result, publish_once, store_result
from mac_orchestrator.result_policy import ResultPolicy
from mac_orchestrator.task import parse_cloud_task


def iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat()


def observation(task_id, *, limit=1):
    raw = json.dumps({
        "schema_version": "1", "task_id": task_id, "title": "Fixture",
        "session_backend": "chatgpt_ui", "mode": "read_only",
        "repository": "jason-xhy/m6-eda-agent", "branch": "main",
        "objective": "Read synthetic API documentation.", "acceptance_criteria": ["Record evidence"],
        "allowed_tools": ["companion.eda.doc_api"], "max_runtime_minutes": 1, "max_tool_calls": limit,
        "created_at": iso(990), "expires_at": iso(1200), "requested_by_commit": "a" * 40,
    }).encode()
    task, digest = parse_cloud_task(raw, now=datetime.fromtimestamp(1000, timezone.utc))
    return PendingTask(task, digest, "b" * 40, "c" * 40, f"inbox/{task_id}.json", raw)


class BRuntimeResultTests(unittest.TestCase):
    task_id = "D004-FIXTURE-001"
    session = "fixture-chat"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tasks, self.messages, self.sessions, self.outbox = (
            self.root / f"{name}.db" for name in ("tasks", "messages", "sessions", "outbox"))
        self.now = 1001
        self.inbox = Mock(return_value=[observation("UNRELATED-001"), observation(self.task_id)])
        self.submit = Mock(side_effect=self.verified_send)
        self.chat = Mock(side_effect=self.complete_evidence)
        self.mac = Mock(side_effect=self.evidence)
        self.remote = {}
        self.read = Mock(side_effect=self.remote.get)
        self.create = Mock(side_effect=self.create_remote)
        self.policy_lookup = Mock(side_effect=proposal)
        self.verify_policy = Mock(side_effect=verify_fixture)

    def verified_send(self, **request):
        self.assertEqual(request["task_id"], self.task_id)
        self.assertEqual(request["attempt"], 1)
        self.assertEqual(request["deadline"], 1061)
        return {"schema_version": "1", "outcome": "verified", "session_ref": self.session,
                "message_id": request["message_id"],
                "prompt_sha256": hashlib.sha256(request["prompt"].encode()).hexdigest()}

    def evidence(self, binding, deadline):
        self.assertEqual(binding["session_ref"], self.session)
        self.assertEqual(binding["attempt"], 1)
        self.assertEqual(deadline, 1061)
        return {"schema_version": "1", "binding": binding, "calls": [dict(CALL)]}

    def complete_evidence(self, binding, deadline):
        return CompleteChatObservation(fixture_request({"session_ref": self.session}),
                                       self.evidence(binding, deadline))

    def create_remote(self, path, wire):
        if path in self.remote:
            raise FileExistsError
        self.remote[path] = wire

    def dispatch(self, **options):
        return dispatch_once(self.tasks, self.messages, self.sessions, task_id=self.task_id,
                             builder_id="fixture-builder", workspace_id="fixture-workspace",
                             fetch_pending=self.inbox, submit=self.submit, clock=lambda: self.now,
                             **options)

    def collect(self, **options):
        policy = ResultPolicy(self.policy_lookup, self.verify_policy, self.chat, self.mac)
        arguments = dict(read_chat=self.chat, read_mac=self.mac, policy=policy)
        arguments.update(options)
        return collect_once(self.tasks, self.messages, self.sessions, self.outbox,
                            task_id=self.task_id, attempt=1, clock=lambda: self.now, **arguments)

    def publish(self, **options):
        options.setdefault("verify_policy", self.verify_policy)
        return publish_once(self.outbox, task_id=self.task_id, attempt=1,
                            read=self.read, create=self.create, **options)

    def test_default_does_not_call_adapters_or_open_stores(self):
        for operation in (self.dispatch, self.collect, self.publish):
            self.assertEqual(operation()["status"], "disabled")
        for adapter in (self.inbox, self.submit, self.chat, self.mac, self.read, self.create):
            adapter.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_local_observation_is_consumed_at_the_b_runtime_entry(self):
        for reason in ("AUTH_UNAVAILABLE", "QUOTA_EXHAUSTED"):
            with self.subTest(reason=reason):
                self.setUp()
                available = Mock(return_value=reason)
                for _ in range(2):
                    result = self.dispatch(enabled=True, availability=available)
                    self.assertEqual((result["status"], result["code"]), ("queued", reason))
                task = get_task(self.tasks, self.task_id, include_payload=True)
                message_id, _ = bootstrap_message(task)
                observed = json.loads(subprocess.check_output([
                    sys.executable, "-B", "-c",
                    "from pathlib import Path; import json,sys; from mac_companion import delivery,supervisor; "
                    "from mac_orchestrator.registry import get_session; "
                    "t,m,s=map(Path,sys.argv[1:4]); i,j=sys.argv[4:]; "
                    "print(json.dumps([supervisor.get_task(t,i,read_only=True),"
                    "delivery.get_delivery(m,j),get_session(s,i)]))",
                    str(self.tasks), str(self.messages), str(self.sessions), self.task_id, message_id,
                ]))
                task, message, session = observed
                self.assertEqual((task["task_id"], task["status"], task["attempt_count"]),
                                 (self.task_id, "ready", 0))
                self.assertEqual((message["message_id"], message["status"], message["attempts"],
                                  message["last_error_code"]), (message_id, "pending", 0, reason))
                self.assertIsNone(session)
                self.assertEqual(available.call_count, 2)
                self.submit.assert_not_called()
                available.return_value = "available"
                self.assertEqual(self.dispatch(enabled=True, availability=available)["status"], "delivered")
                self.assertEqual(self.dispatch(enabled=True, availability=available)["status"], "skipped")
                self.submit.assert_called_once()
                self.assertEqual(self.submit.call_args.kwargs["message_id"], message_id)

    def test_postclaim_unavailable_keeps_legacy_b_runtime_path(self):
        self.submit.side_effect = None
        self.submit.return_value = {"schema_version": "1", "outcome": "not_sent"}
        result = self.dispatch(enabled=True, availability=lambda: "available")
        self.assertEqual(result["code"], "NO_EFFECT_CONFIRMED")
        self.submit.assert_called_once()
        self.assertEqual(get_task(self.tasks, self.task_id)["attempt_count"], 1)
        self.assertEqual(get_session(self.sessions, self.task_id)["session_state"], "blocked")

    def test_enabled_exact_dispatch_collect_publish_no_completion(self):
        self.assertEqual(self.dispatch(enabled=True)["status"], "delivered")
        self.assertIsNone(get_task(self.tasks, "UNRELATED-001"))
        self.assertEqual(self.dispatch(enabled=True)["status"], "skipped")
        self.submit.assert_called_once()
        self.assertEqual(self.collect(enabled=True)["status"], "captured")
        self.assertEqual(self.collect(enabled=True)["status"], "already_captured")
        self.assertEqual(self.publish(enabled=True)["status"], "published")
        self.assertEqual(self.publish(enabled=True)["status"], "already_published")
        self.chat.assert_called_once()
        self.mac.assert_called_once()
        self.create.assert_called_once()
        path = f"outbox/b/{self.task_id}/attempt-1.json"
        wire = json.loads(self.remote[path])
        self.assertEqual(wire["binding"]["task_id"], self.task_id)
        self.assertEqual(wire["binding"]["session_ref"], self.session)
        self.assertEqual(wire["calls"][0]["stdout_sha256"], "f" * 64)
        self.assertEqual(set(wire), {"schema_version", "binding", "native_request_sha256", "calls"})
        self.assertEqual(wire["native_request_sha256"], fixture_request(wire["binding"]))
        self.assertEqual(wire["schema_version"], "3")
        self.assertEqual(get_task(self.tasks, self.task_id)["status"], "running")

    def test_cross_session_observation_blocks_capture_and_publication(self):
        self.dispatch(enabled=True)

        def unrelated(binding, deadline):
            report = self.evidence(binding, deadline)
            report["binding"] = dict(binding, session_ref="other-chat")
            return report

        self.mac.side_effect = unrelated
        self.assertEqual(self.collect(enabled=True)["status"], "blocked")
        self.assertEqual(self.publish(enabled=True)["status"], "not_found")
        self.create.assert_not_called()

    def test_duplicate_exact_inbox_entries_fail_before_import(self):
        self.inbox.return_value = [observation(self.task_id), observation(self.task_id)]
        self.assertEqual(self.dispatch(enabled=True)["status"], "blocked")
        self.assertEqual(list(self.root.iterdir()), [])
        self.submit.assert_not_called()

    def store_historical_result(self):
        wire = b'{"schema_version":"1","binding":{},"calls":[]}'
        store_result(self.outbox, task_id=self.task_id, attempt=1, wire=wire)
        return wire

    def test_historical_v1_cannot_be_acknowledged_by_collector(self):
        self.store_historical_result()
        snapshot = self.outbox.read_bytes()
        self.assertEqual(self.collect(enabled=True)["status"], "blocked")
        self.chat.assert_not_called()
        self.mac.assert_not_called()
        self.assertEqual(self.outbox.read_bytes(), snapshot)

    def test_historical_v1_cannot_be_acknowledged_or_created_remotely(self):
        key = f"outbox/b/{self.task_id}/attempt-1.json"
        wire = self.store_historical_result()
        snapshot = self.outbox.read_bytes()
        for present in (True, False):
            with self.subTest(remote_already_has_same_bytes=present):
                self.remote.clear()
                if present:
                    self.remote[key] = wire
                before = dict(self.remote)
                self.assertEqual(self.publish(enabled=True)["status"], "blocked")
                self.assertEqual(self.remote, before)
        for adapter in (self.chat, self.mac, self.read, self.create):
            adapter.assert_not_called()
        self.assertEqual(self.outbox.read_bytes(), snapshot)

    def test_missing_proof_blocks_before_chat_and_mac(self):
        self.dispatch(enabled=True)
        self.assertEqual(self.collect(enabled=True, policy=None)["status"], "blocked")
        self.policy_lookup.side_effect = OSError("fixture authority unavailable")
        self.assertEqual(self.collect(enabled=True)["status"], "blocked")
        self.policy_lookup.side_effect = lambda _: None
        self.assertEqual(self.collect(enabled=True)["status"], "blocked")
        self.assertEqual(self.publish(enabled=True)["status"], "not_found")
        for adapter in (self.chat, self.mac, self.read, self.create):
            adapter.assert_not_called()
        self.assertFalse(self.outbox.exists())

    def test_invalid_proof_bindings_and_tool_inventory_block_before_readers(self):
        self.dispatch(enabled=True)
        cases = {
            "result version": lambda b: proposal(b, result_version="1"),
            "unanchored result version": lambda b: proposal(b, result_version="2"),
            "proof version": lambda b: proposal(b, schema_version="9"),
            "unanchored proof version": lambda b: proposal(b, schema_version="1"),
            "pre-send request": lambda b: proposal(b, pre_request="0" * 64),
            "post-run request": lambda b: proposal(b, post_request="0" * 64),
            "task": lambda b: proposal(dict(b, task_id="OTHER-001")),
            "session": lambda b: proposal(dict(b, session_ref="different-chat")),
            "attempt": lambda b: proposal(dict(b, attempt=2)),
            "delivery attempt": lambda b: proposal(dict(b, delivery_attempt=2)),
            "manifest": lambda b: proposal(dict(b, manifest_sha256="0" * 64)),
            "source": lambda b: proposal(dict(b, source_commit_sha="0" * 40)),
            "request": lambda b: proposal(dict(b, prompt_sha256="0" * 64)),
            "bytes": lambda b: proposal(b, result_sha256="0" * 64),
            "extra host tool": lambda b: proposal(b, effective_tools=[TOOL, "functions.exec"]),
            "tool outside task": lambda b: proposal(b, effective_tools=[TOOL, "companion.health"]),
            "missing inventory": lambda b: proposal(b, effective_tools=[]),
            "different call limit": lambda b: proposal(b, max_tool_calls=2),
            "untrusted issuer": lambda b: (proposal(b)[0], b"untrusted"),
        }
        for case, candidate in cases.items():
            with self.subTest(case=case):
                self.policy_lookup.side_effect = candidate
                self.assertEqual(self.collect(enabled=True)["status"], "blocked")
                for adapter in (self.chat, self.mac, self.read, self.create):
                    adapter.assert_not_called()
                self.assertFalse(self.outbox.exists())

    def test_disabled_or_replaced_reader_blocks_before_evidence(self):
        self.dispatch(enabled=True)
        disabled = Mock(enabled=False)
        trusted = ResultPolicy(self.policy_lookup, self.verify_policy, self.chat, disabled)
        self.assertEqual(self.collect(enabled=True, policy=trusted, read_mac=disabled)["status"], "blocked")
        replacement = Mock()
        self.assertEqual(self.collect(enabled=True, read_chat=replacement)["status"], "blocked")
        for adapter in (self.policy_lookup, self.chat, self.mac, disabled, replacement,
                        self.read, self.create):
            adapter.assert_not_called()
        self.assertFalse(self.outbox.exists())

    def test_corroborated_calls_must_match_the_attested_bytes(self):
        self.dispatch(enabled=True)
        other_call = dict(CALL, stdout_sha256="9" * 64)
        self.policy_lookup.side_effect = lambda binding: proposal(binding, [other_call])
        self.assertEqual(self.collect(enabled=True)["status"], "blocked")
        self.chat.assert_called_once()
        self.mac.assert_called_once()
        self.assertEqual(self.publish(enabled=True)["status"], "not_found")
        self.read.assert_not_called()
        self.create.assert_not_called()
        self.assertFalse(self.outbox.exists())

    def test_verified_row_with_unavailable_or_replaced_trust_cannot_succeed(self):
        self.dispatch(enabled=True)
        self.assertEqual(self.collect(enabled=True)["status"], "captured")
        snapshot = self.outbox.read_bytes()
        self.chat.reset_mock()
        self.mac.reset_mock()
        self.assertEqual(self.publish(enabled=True, verify_policy=None)["status"], "blocked")
        for side_effect in (lambda _: None, OSError("fixture verifier unavailable")):
            self.verify_policy.side_effect = side_effect
            self.assertEqual(self.collect(enabled=True)["status"], "blocked")
            self.assertEqual(self.publish(enabled=True)["status"], "blocked")
        for adapter in (self.chat, self.mac, self.read, self.create):
            adapter.assert_not_called()
        self.assertEqual(self.outbox.read_bytes(), snapshot)

    def test_matching_stdout_without_matching_call_identity_is_rejected(self):
        self.dispatch(enabled=True)

        def unrelated_call(binding, deadline):
            report = self.evidence(binding, deadline)
            report["calls"][0]["call_id_sha256"] = "a" * 64
            return report

        self.mac.side_effect = unrelated_call
        self.assertEqual(self.collect(enabled=True)["status"], "blocked")
        self.assertEqual(self.publish(enabled=True)["status"], "not_found")
        self.create.assert_not_called()

    def test_missing_mac_evidence_remains_pending(self):
        self.dispatch(enabled=True)
        self.mac.side_effect = None
        self.mac.return_value = None
        self.assertEqual(self.collect(enabled=True)["status"], "pending")
        self.assertEqual(self.publish(enabled=True)["status"], "not_found")
        self.read.assert_not_called()
        self.assertEqual(get_task(self.tasks, self.task_id)["status"], "running")

    def test_saved_bytes_survive_lost_transport_and_are_retried_after_lease(self):
        self.dispatch(enabled=True)
        self.collect(enabled=True)
        self.create.side_effect = OSError("fixture connection down")
        self.assertEqual(self.publish(enabled=True)["status"], "retry")
        first = self.create.call_args.args
        self.now = 1300
        self.assertEqual(recover_expired_tasks(self.tasks, now=self.now), [self.task_id])
        self.assertEqual(self.collect(enabled=True)["status"], "already_captured")
        self.create.side_effect = self.create_remote
        self.assertEqual(self.publish(enabled=True)["status"], "published")
        self.assertEqual(self.create.call_args.args, first)
        self.chat.assert_called_once()
        self.mac.assert_called_once()
        self.assertEqual(get_task(self.tasks, self.task_id)["status"], "interrupted")

    def test_read_adapters_join_native_and_mac_receipt_then_write_fixture_branch(self):
        self.session = CHAT_ID
        self.assertEqual(self.dispatch(enabled=True)["status"], "delivered")
        request = self.submit.call_args.kwargs
        scope = attempt_scope(*(request[key] for key in
                              ("task_id", "attempt", "manifest_sha256", "source_commit_sha")))
        owner = D004AttemptOwner(self.tasks, self.task_id, 1, clock=lambda: self.now)
        guard = ExecutionGuard(owner)
        result = guard.invoke(scope, "companion.eda.doc_api", {"class_name": "Fixture"},
                              lambda: {"status": "success", "exit_code": 0,
                                       "stdout_sha256": "f" * 64})
        source = Mock(return_value=None)
        self.chat = ChatConversationReader(source, app_id=APP, enabled=True, clock=lambda: self.now)
        self.mac = MacReceiptReader(owner.read_receipts, enabled=True, clock=lambda: self.now)
        call = result["d004_receipt"]["call"]
        self.policy_lookup.side_effect = lambda binding: proposal(binding, [call])
        self.assertEqual(self.collect(enabled=True)["status"], "pending")
        source.return_value = native_turn(CHAT_ID, request["prompt"], result["d004_receipt"])
        self.assertEqual(self.collect(enabled=True)["status"], "captured")
        path = f"outbox/b/{self.task_id}/attempt-1.json"
        api = GitHub(path)
        remote = PrivateGitHubOutbox(REPO, BRANCH, "fixture", enabled=True, api=api)
        self.read, self.create = remote.read, remote.create
        self.assertEqual(self.publish(enabled=True)["status"], "published")
        self.assertEqual(json.loads(api.wire)["calls"], [result["d004_receipt"]["call"]])
        self.assertEqual(self.publish(enabled=True)["status"], "already_published")
        self.assertEqual(len(api.writes), 1)
        self.assertEqual(get_task(self.tasks, self.task_id)["status"], "running")

    def native_chat_reader(self, *, extra_tool=None):
        self.session = CHAT_ID
        self.assertEqual(self.dispatch(enabled=True)["status"], "delivered")
        request = self.submit.call_args.kwargs
        scope = attempt_scope(*(request[field] for field in
                              ("task_id", "attempt", "manifest_sha256", "source_commit_sha")))
        binding = {"session_ref": CHAT_ID, "attempt": 1}
        call = self.evidence(binding, 1061)["calls"][0]
        response = native_turn(CHAT_ID, request["prompt"], {"schema_version": "1", "scope": scope, "call": call})
        if extra_tool == "response":
            response["messages"].insert(-1, {
                "id": "extra", "author": {"role": "tool", "name": "functions.exec"},
                "metadata": {"turn_exchange_id": EXCHANGE},
            })
        if extra_tool == "request":
            response["messages"].insert(-1, {
                "id": "extra", "author": {"role": "assistant"}, "recipient": "functions.exec",
                "metadata": {"turn_exchange_id": EXCHANGE},
            })
        source = Mock(return_value=response)
        self.chat = ChatConversationReader(source, app_id=APP, enabled=True, clock=lambda: self.now)
        return source

    def test_completed_native_chat_turn_is_captured_via_regular_collector(self):
        source = self.native_chat_reader()
        self.assertEqual(self.collect(enabled=True)["status"], "captured")
        source.assert_called_once_with(CHAT_ID, 1061)
        self.mac.assert_called_once()
        self.assertEqual(get_task(self.tasks, self.task_id)["status"], "running")

    def test_matching_native_receipt_with_extra_tool_cannot_publish(self):
        self.native_chat_reader(extra_tool="response")
        self.assertEqual(self.collect(enabled=True)["code"], "RESULT_UNVERIFIED")
        self.mac.assert_not_called()
        self.assertEqual(self.publish(enabled=True)["status"], "not_found")
        self.create.assert_not_called()
        self.assertEqual(get_task(self.tasks, self.task_id)["status"], "running")

    def test_matching_native_receipt_with_extra_request_alone_cannot_publish(self):
        source = self.native_chat_reader(extra_tool="request")
        self.assertEqual(self.collect(enabled=True)["code"], "RESULT_UNVERIFIED")
        source.assert_called_once()
        self.mac.assert_not_called()
        self.assertEqual(self.publish(enabled=True)["status"], "not_found")
        self.read.assert_not_called()
        self.create.assert_not_called()

    def assert_capture_blocked_without_transport(self):
        self.assertEqual(self.collect(enabled=True), {
            "schema_version": "1", "status": "blocked", "code": "RESULT_UNVERIFIED",
        })
        self.assertEqual(self.publish(enabled=True)["status"], "not_found")
        self.mac.assert_not_called()
        self.read.assert_not_called()
        self.create.assert_not_called()

    def test_consistent_native_request_replacement_cannot_publish(self):
        source = self.native_chat_reader()
        messages = source.return_value["messages"]
        for change_user, change_exchange in ((True, False), (False, True), (True, True)):
            with self.subTest(user=change_user, exchange=change_exchange):
                messages[0]["id"] = "other-user" if change_user else "user"
                for message in messages:
                    message["metadata"]["turn_exchange_id"] = "other-exchange" if change_exchange else EXCHANGE
                self.assert_capture_blocked_without_transport()

    def test_same_exchange_request_before_bootstrap_cannot_publish(self):
        source = self.native_chat_reader(extra_tool="request")
        messages = source.return_value["messages"]
        messages.insert(0, messages.pop(-2))
        self.assert_capture_blocked_without_transport()

    def test_selector_reader_cannot_capture_even_when_trusted_wiring_selects_it(self):
        source = self.native_chat_reader(extra_tool="request")
        self.assert_capture_blocked_without_transport()
        page = Page()
        page.url = f"https://chatgpt.com/c/{CHAT_ID}"
        page.posted = [self.submit.call_args.kwargs["prompt"]]
        page.receipts = [source.return_value["messages"][2]["content"]["text"]]
        selector = ChatWeb(page, authorized=None, composer=None, send=None,
                           native_receipts="native", turn_complete="done",
                           enabled=True, clock=lambda: self.now)
        self.chat = selector.read_result
        self.assertIsNotNone(self.chat(self.policy_lookup.call_args.args[0], 1061))
        self.assert_capture_blocked_without_transport()

    def test_recovery_between_final_context_read_and_outbox_write_blocks_first_save(self):
        self.dispatch(enabled=True)

        def recover_then_store(*args, **kwargs):
            self.assertEqual(recover_expired_tasks(self.tasks, now=1300), [self.task_id])
            return store_result(*args, **kwargs)

        with patch("mac_orchestrator.result_evidence.store_result", side_effect=recover_then_store):
            self.assertEqual(self.collect(enabled=True), {
                "schema_version": "1", "status": "blocked", "code": "RESULT_UNVERIFIED",
            })
        self.assertEqual(get_task(self.tasks, self.task_id)["status"], "interrupted")
        self.assertEqual(self.publish(enabled=True)["status"], "not_found")
        self.read.assert_not_called()
        self.create.assert_not_called()

    def test_session_owner_wins_between_final_context_read_and_first_save(self):
        self.native_chat_reader()
        outcomes = []

        def quarantine_then_store(*args, **kwargs):
            outcomes.append(transition_session(self.sessions, task_id=self.task_id,
                                               session_state="unknown")["session_state"])
            return store_result(*args, **kwargs)

        with patch("mac_orchestrator.result_evidence.store_result", side_effect=quarantine_then_store):
            self.assertEqual(self.collect(enabled=True)["status"], "blocked")
        self.assertEqual(outcomes, ["unknown"])
        self.assertEqual(get_session(self.sessions, self.task_id)["session_state"], "unknown")
        self.assertEqual(get_task(self.tasks, self.task_id)["status"], "running")
        self.assertIsNone(load_result(self.outbox, task_id=self.task_id, attempt=1))
        self.assertEqual(self.publish(enabled=True)["status"], "not_found")
        self.read.assert_not_called()
        self.create.assert_not_called()
