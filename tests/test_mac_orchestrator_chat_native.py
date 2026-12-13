"""Branches of the authenticated ChatGPT conversation evidence adapter."""
import hashlib
import json
import unittest
from contextlib import nullcontext
from unittest.mock import Mock

from mac_orchestrator.chat_native import ChatConversationReader, inspect_native_turn, read_page_conversation
from mac_orchestrator.receipt_scope import attempt_scope
from tests.d004_adapter_fixture import APP, CHAT_ID, EXCHANGE, native_turn
from tests.d004_policy_fixture import fixture_request


class ChatNativeTests(unittest.TestCase):
    def setUp(self):
        self.prompt = "Synthetic read-only Companion request"
        self.binding = {"task_id": "NATIVE-FIXTURE", "attempt": 1, "session_ref": CHAT_ID,
                        "manifest_sha256": "a" * 64, "source_commit_sha": "b" * 40,
                        "prompt_sha256": hashlib.sha256(self.prompt.encode()).hexdigest()}
        self.scope = attempt_scope("NATIVE-FIXTURE", 1, "a" * 64, "b" * 40)
        self.call = {"call_id_sha256": "c" * 64, "tool": "companion.eda.doc_api",
                     "parameters_sha256": "d" * 64, "stdout_sha256": "e" * 64,
                     "status": "success", "exit_code": 0}
        self.receipt = {"schema_version": "1", "scope": self.scope, "call": self.call}
        self.conversation = native_turn(CHAT_ID, self.prompt, self.receipt)
        self.get = Mock(return_value=self.conversation)

    def reader(self, **options):
        kwargs = {"enabled": True, "clock": lambda: 10}
        kwargs.update(options)
        return ChatConversationReader(self.get, app_id=APP, **kwargs)

    def test_native_receipt_from_matching_completed_exchange(self):
        outcome = self.reader()(self.binding, 20)
        self.assertEqual(outcome.receipts["calls"], [self.call])
        self.assertEqual(outcome.receipts["binding"], self.binding)
        self.assertEqual(outcome.native_request_sha256, fixture_request(self.binding))
        self.get.assert_called_once_with(CHAT_ID, 20)

    def test_disabled_expired_and_wrong_session_avoid_request(self):
        self.assertIsNone(self.reader(enabled=False)(self.binding, 20))
        self.assertIsNone(self.reader()(self.binding, 10))
        with self.assertRaises(OSError):
            self.reader()(dict(self.binding, session_ref="wrong"), 20)
        self.get.assert_not_called()

    def test_incomplete_turn_or_partial_conversation_is_pending(self):
        self.conversation["messages"][-1]["end_turn"] = False
        self.assertIsNone(self.reader()(self.binding, 20))
        self.conversation["messages"][-1]["end_turn"] = True
        self.conversation["page_info"]["has_next_page"] = True
        self.assertIsNone(self.reader()(self.binding, 20))

    def test_assistant_prose_is_never_a_tool_receipt(self):
        self.conversation["messages"].pop(2)
        self.conversation["messages"][-1]["content"] = {
            "content_type": "text", "parts": [json.dumps({"d004_receipt": self.receipt})]}
        self.assertIsNone(self.reader()(self.binding, 20))

    def test_other_tool_allows_diagnostic_pair_but_blocks_collector(self):
        self.conversation["messages"].insert(3, {"id": "extra", "author": {
            "role": "tool", "name": "functions.exec"}, "metadata": {"turn_exchange_id": EXCHANGE}})
        scoped, unexpected = inspect_native_turn(self.conversation, self.binding, APP)
        self.assertEqual(scoped["calls"], [self.call])
        self.assertEqual(unexpected, ("functions.exec",))
        with self.assertRaisesRegex(OSError, "Unexpected native tool"):
            self.reader()(self.binding, 20)

    def test_extra_tool_request_without_response_blocks_collector(self):
        self.conversation["messages"].insert(-1, {
            "id": "extra-request", "author": {"role": "assistant"},
            "recipient": "functions.exec", "metadata": {"turn_exchange_id": EXCHANGE},
        })
        with self.assertRaisesRegex(OSError, "Unexpected native tool"):
            self.reader()(self.binding, 20)

    def test_unclassified_recipient_blocks_complete_reader_only(self):
        for author in ({}, {"role": "fixture_unknown"}, {"role": None},
                       {"role": []}, {"role": "system"}):
            with self.subTest(author=author):
                doc = native_turn(CHAT_ID, self.prompt, self.receipt)
                extra = {"id": "extra", "author": author, "recipient": "functions.exec",
                         "metadata": {"turn_exchange_id": EXCHANGE}}
                doc["messages"].insert(-1, extra)
                self.get.return_value = doc
                diagnostic, unexpected = inspect_native_turn(doc, self.binding, APP)
                self.assertEqual(diagnostic["calls"], [self.call])
                self.assertEqual(unexpected, ())
                with self.assertRaisesRegex(OSError, "Unclassified native Chat recipient"):
                    self.reader()(self.binding, 20)
                extra["recipient"] = "all"
                self.assertEqual(self.reader()(self.binding, 20).receipts["calls"], [self.call])

    def test_unclassified_response_markers_block_complete_reader_only(self):
        for author, resource, recipient in (
            ({"name": "api_tool.call_tool"}, True, {}),
            ({"name": "api_tool.call_tool", "role": None}, False, {"recipient": None}),
            ({"role": "fixture_unknown"}, True, {"recipient": "all"}),
            ({"role": []}, True, {}),
            ({"name": "api_tool.call_tool", "role": "assistant"}, True, {"recipient": "all"}),
            ({"name": "api_tool.call_tool", "role": "system"}, False, {}),
        ):
            with self.subTest(author=author, resource=resource, recipient=recipient):
                doc = native_turn(CHAT_ID, self.prompt, self.receipt)
                response = doc["messages"][2]
                metadata = dict(response["metadata"])
                if not resource:
                    del metadata["invoked_resource"]
                extra = dict(response, id="extra-response", author=author, metadata=metadata,
                             **recipient)
                doc["messages"].insert(-1, extra)
                self.get.return_value = doc
                diagnostic, unexpected = inspect_native_turn(doc, self.binding, APP)
                self.assertEqual(diagnostic["calls"], [self.call])
                self.assertEqual(unexpected, ())
                with self.assertRaisesRegex(OSError, "Unclassified native Chat response"):
                    self.reader()(self.binding, 20)

    def test_neutral_record_with_ordinary_metadata_remains_collectable(self):
        for route in ({}, {"recipient": None}, {"recipient": "all"}):
            with self.subTest(route=route):
                doc = native_turn(CHAT_ID, self.prompt, self.receipt)
                doc["messages"].insert(-1, {
                    "id": "neutral", "author": {},
                    "metadata": {"parent_id": "tool", "turn_exchange_id": EXCHANGE},
                    **route,
                })
                self.get.return_value = doc
                self.assertEqual(self.reader()(self.binding, 20).receipts["calls"], [self.call])

    def test_rejects_cross_turn_scope_prompt_and_wrong_companion(self):
        for change in ("turn", "scope", "prompt", "app", "parent", "conversation", "duplicate", "reverse"):
            with self.subTest(change=change):
                doc = native_turn(CHAT_ID, self.prompt, self.receipt)
                message = doc["messages"][2]
                if change == "turn":
                    message["metadata"]["turn_exchange_id"] = "other"
                elif change == "scope":
                    message["content"]["text"] = json.dumps({"d004_receipt": dict(self.receipt, scope="0"*64)})
                elif change == "prompt":
                    doc["messages"][0]["content"]["parts"] = ["unrelated prompt"]
                elif change == "app":
                    message["metadata"]["invoked_resource"]["app_name"] = "Other app"
                elif change == "parent":
                    message["metadata"]["parent_id"] = "unknown"
                elif change == "conversation":
                    doc["conversation_id"] = "other"
                elif change == "duplicate":
                    doc["messages"].insert(2, dict(message))
                else:
                    doc["messages"][1:3] = reversed(doc["messages"][1:3])
                self.get.return_value = doc
                with self.assertRaises(OSError):
                    self.reader()(self.binding, 20)

    def test_bound_browser_reads_only_the_observed_get(self):
        page = Mock(url=f"https://chatgpt.com/c/{CHAT_ID}")
        response = Mock(url=f"https://chatgpt.com/backend-api/conversations/{CHAT_ID}?num_turns=10",
                        status=200)
        response.request.method = "GET"
        response.body.return_value = json.dumps(self.conversation).encode()
        response.header_value.return_value = "application/json"
        page.expect_response.side_effect = lambda predicate, **_: (
            self.assertTrue(predicate(response)) or nullcontext(Mock(value=response)))
        self.assertEqual(read_page_conversation(page, CHAT_ID, 20, clock=lambda: 10), self.conversation)
        page.reload.assert_called_once()
        pred = page.expect_response.call_args.args[0]
        response.request.method = "POST"
        self.assertFalse(pred(response))
        page.url = "https://example.test/"
        self.assertIsNone(read_page_conversation(page, CHAT_ID, 20, clock=lambda: 10))
        page.reload.assert_called_once()
