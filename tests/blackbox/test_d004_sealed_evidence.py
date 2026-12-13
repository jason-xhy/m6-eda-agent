"""Exercise the offline A-to-native parity contract without a product connection."""
import hashlib
import json
import socket
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from mac_companion.d004_execution import ExecutionDenied, ExecutionGuard
from mac_companion.d004_fixture_executor import serve_fixture_execution
from mac_companion.d004_fixture_ipc import request_execution
from mac_companion.d004_owner import D004AttemptOwner
from mac_orchestrator.chat_native import compare_sealed_native_turn
from mac_orchestrator.receipt_scope import digest
from tests.d004_adapter_fixture import APP, CHAT_ID, native_turn
from tests.d004_execution_fixture import ARGS, DOC, active_task


class SealedEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        tasks = Path(temp.name) / "a.sqlite3"
        self.binding, self.scope = active_task(tasks, limit=3)
        self.owner = D004AttemptOwner(tasks, "FIXTURE-001", 1, clock=lambda: 1010)
        self.guard = ExecutionGuard(self.owner)
        self.prompt = "Read a public reference"
        self.binding.update(session_ref=CHAT_ID, prompt_sha256=hashlib.sha256(self.prompt.encode()).hexdigest())

    def invoke(self, run):
        return self.guard.invoke(self.scope, "companion.eda.doc_api", ARGS, run)

    def compare(self, conversation):
        return compare_sealed_native_turn(conversation, self.binding, APP, read_snapshot=self.owner.snapshot)

    def turn(self, result):
        conversation = native_turn(CHAT_ID, self.prompt, result["d004_receipt"])
        conversation["messages"][2]["content"]["text"] = json.dumps(result, indent=1)
        return conversation

    def test_complete_call_matches_only_after_seal_and_rejects_changed_result(self):
        result = self.invoke(lambda: DOC)
        self.assertIsNone(self.compare(self.turn(result)))
        self.owner.seal(self.scope)
        matched = self.compare(self.turn(result))
        self.assertEqual(matched, {"schema_version": "1", "scope": self.scope,
                                  "calls": [dict(result["d004_receipt"]["call"], result_sha256=digest(DOC))]})
        altered = dict(result, stdout_redacted="different text with the same receipt and stdout digest")
        with self.assertRaisesRegex(OSError, "differ from sealed"):
            self.compare(self.turn(altered))
        duplicated = self.turn(result)
        payload = duplicated["messages"][2]["content"]
        payload["text"] = '{"stdout_redacted":"shadow",' + payload["text"][1:]
        with self.assertRaisesRegex(OSError, "Invalid Companion tool result JSON"):
            self.compare(duplicated)
        late = Mock()
        with self.assertRaisesRegex(ExecutionDenied, "D004_CALL_NOT_ADMITTED"):
            self.invoke(late)
        late.assert_not_called()
        self.assertEqual(self.compare(self.turn(result)), matched)

    def test_ipc_result_matches_native_fixture_and_changed_body_is_rejected(self):
        server, child = socket.socketpair()
        with server, child, ThreadPoolExecutor() as pool:
            worker = pool.submit(serve_fixture_execution, server, self.owner, self.scope)
            result = request_execution(child, "companion.eda.doc_api", ARGS)
            worker.result(timeout=10)
        self.assertIsNone(self.compare(self.turn(result)))
        self.owner.seal(self.scope)
        receipt = result["d004_receipt"]
        body = {key: value for key, value in result.items() if key != "d004_receipt"}
        self.assertEqual(self.compare(self.turn(result)), {
            "schema_version": "1", "scope": self.scope,
            "calls": [dict(receipt["call"], result_sha256=digest(body))],
        })
        with self.assertRaisesRegex(OSError, "differ from sealed"):
            self.compare(self.turn(dict(result, stdout_redacted="listener-modified body")))

    def test_missing_result_and_extra_tool_block_the_sealed_comparison(self):
        first = self.invoke(lambda: DOC)
        second = self.invoke(lambda: dict(DOC, stdout_redacted="another synthetic result"))
        self.owner.seal(self.scope)
        conversation = self.turn(first)
        with self.assertRaisesRegex(OSError, "differ from sealed"):
            self.compare(conversation)
        _, request, response, _ = self.turn(second)["messages"]
        request["id"] = "call-2"
        response["id"] = "tool-2"
        response["metadata"]["parent_id"] = "call-2"
        conversation["messages"][-1:-1] = [request, response]
        self.assertEqual({call["call_id_sha256"] for call in self.compare(conversation)["calls"]},
                         {first["d004_receipt"]["call"]["call_id_sha256"],
                          second["d004_receipt"]["call"]["call_id_sha256"]})
        extra = dict(request, id="extra", recipient="fixture.extra")
        conversation["messages"][-1:-1] = [extra]
        with self.assertRaisesRegex(OSError, "Unexpected native tool"):
            self.compare(conversation)

    def test_local_call_failure_cannot_masquerade_as_complete_chat_result(self):
        first = self.invoke(lambda: DOC)
        with self.assertRaisesRegex(ExecutionDenied, "D004_TOOL_FAILED"):
            self.invoke(Mock(side_effect=OSError("fixture unavailable")))
        self.owner.seal(self.scope)
        failed_receipt, _ = next((receipt, sha) for receipt, sha in self.owner.snapshot(self.scope)
                                 if receipt["call"]["status"] == "local_error")
        conversation = self.turn(first)
        _, request, response, _ = self.turn({"d004_receipt": failed_receipt})["messages"]
        request["id"] = "failed-call"
        response["id"] = "failed-response"
        response["metadata"]["parent_id"] = "failed-call"
        conversation["messages"][-1:-1] = [request, response]
        with self.assertRaisesRegex(OSError, "differ from sealed"):
            self.compare(conversation)
