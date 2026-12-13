"""Branch tests for the concrete Chat, Mac receipt and GitHub adapters."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from mac_companion.d004_execution import ExecutionGuard, ExecutionDenied
from mac_companion.d004_owner import D004AttemptOwner
from mac_companion.d004_receipts import read_scope
from mac_orchestrator.chat_web import ChatWeb, MacReceiptReader, _sha
from mac_orchestrator.github_outbox import PrivateGitHubOutbox
from mac_orchestrator.receipt_scope import attempt_scope
from tests.d004_adapter_fixture import BRANCH, CHAT_ID, REPO, GitHub, Page
from tests.d004_execution_fixture import active_task


class ChatWebTests(unittest.TestCase):
    def setUp(self):
        self.page = Page()
        self.clock = Mock(return_value=10)
        self.authorize = Mock(return_value=True)
        self.scope = attempt_scope("FIXTURE-001", 1, "a" * 64, "b" * 40)
        self.prompt = f"Pass d004_scope={self.scope} unchanged"
        self.binding = {"task_id": "FIXTURE-001", "attempt": 1, "session_ref": CHAT_ID,
                        "prompt_sha256": _sha(self.prompt), "manifest_sha256": "a" * 64,
                        "source_commit_sha": "b" * 40}

    def adapter(self, enabled=True, native="native"):
        return ChatWeb(self.page, authorized=self.authorize, composer="compose", send="send",
                       native_receipts=native, turn_complete="done", enabled=enabled, clock=self.clock)

    def submit(self, adapter):
        return adapter.submit(task_id="FIXTURE-001", message_id="fixture-message", attempt=1,
                              manifest_sha256="a" * 64, source_commit_sha="b" * 40,
                              prompt=self.prompt, deadline=15)

    def test_ordinary_chat_send_is_held_even_with_authorized_empty_composer(self):
        self.page.locator = Mock(side_effect=self.page.locator)
        self.assertEqual(self.submit(self.adapter())["outcome"], "not_sent")
        self.authorize.assert_not_called()
        self.page.locator.assert_not_called()
        self.page.composer.fill.assert_not_called()
        self.page.send.click.assert_not_called()

    def seed_completed_chat(self):
        self.page.url = f"https://chatgpt.com/c/{CHAT_ID}"
        self.page.posted = [self.prompt]

    def test_missing_native_data_unfinished_turn_and_wrong_prompt_are_pending(self):
        chat = self.adapter()
        self.seed_completed_chat()
        self.assertIsNone(self.adapter(native=None).read_result(self.binding, 15))
        self.page.receipts = ['{"status":"success"}']
        self.assertIsNone(chat.read_result(self.binding, 15))
        self.page.done.is_visible.return_value = False
        self.assertIsNone(chat.read_result(self.binding, 15))
        self.page.done.is_visible.return_value = True
        self.assertIsNone(chat.read_result(dict(self.binding, prompt_sha256="0" * 64), 15))
        self.assertIsNone(chat.read_result(dict(self.binding, session_ref="another"), 15))

    def test_malformed_native_payload_and_wrong_scope_are_rejected(self):
        chat = self.adapter()
        self.seed_completed_chat()
        for text in ("invalid JSON", json.dumps({"d004_receipt": {
                "schema_version": "1", "scope": "b" * 64, "call": {}}})):
            with self.subTest(text=text), self.assertRaises(OSError):
                self.page.receipts = [text]
                chat.read_result(self.binding, 15)


class MacReceiptsTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        tasks = Path(temp.name) / "tasks.db"
        self.binding, self.scope = active_task(tasks, tools=("companion.eda.doc_api", "companion.health"))
        self.owner = D004AttemptOwner(tasks, "FIXTURE-001", 1, clock=lambda: 1010)
        self.guard = ExecutionGuard(self.owner)
        self.path = tasks
        self.tool = Mock(return_value={"status": "success", "exit_code": 0, "stdout_sha256": "d" * 64})

    def test_two_identical_tool_outputs_have_different_ids_and_both_are_logged(self):
        records = [self.guard.invoke(self.scope, "companion.eda.doc_api", {"class_name": "PrivateFixture"},
                                     self.tool)["d004_receipt"] for _ in range(2)]
        self.assertNotEqual(records[0]["call"]["call_id_sha256"], records[1]["call"]["call_id_sha256"])
        self.assertEqual(records[0]["call"]["stdout_sha256"], records[1]["call"]["stdout_sha256"])
        local = MacReceiptReader(self.owner.read_receipts, enabled=True, clock=lambda: 10)(self.binding, 15)
        self.assertCountEqual(local["calls"], [record["call"] for record in records])
        self.assertNotIn(b"PrivateFixture", self.path.read_bytes())
        self.assertEqual(read_scope(self.path, "0" * 64), [])

    def test_invalid_scope_and_misconfigured_store_do_not_invoke_tool(self):
        for scope in ("invalid", None):
            with self.assertRaises(ExecutionDenied):
                self.guard.invoke(scope, "companion.eda.doc_api", {"class_name": "Fixture"}, self.tool)
        self.tool.assert_not_called()
        self.assertEqual(read_scope(self.path, self.scope), [])

    def test_disabled_expired_missing_and_corrupt_local_receipt_store(self):
        source = Mock(side_effect=self.owner.read_receipts)
        self.assertIsNone(MacReceiptReader(source)(self.binding, 15))
        self.assertIsNone(MacReceiptReader(source, enabled=True, clock=lambda: 15)(self.binding, 15))
        source.assert_not_called()
        reader = MacReceiptReader(source, enabled=True, clock=lambda: 10)
        self.assertIsNone(reader(self.binding, 15))
        source.assert_called_once_with(self.scope)
        corrupt = self.path.with_name("corrupt.db")
        corrupt.write_text("not a database")
        corrupt.chmod(0o600)
        broken = D004AttemptOwner(corrupt, "FIXTURE-001", 1)
        with self.assertRaises(OSError):
            MacReceiptReader(broken.read_receipts, enabled=True, clock=lambda: 10)(self.binding, 15)

    def test_receipt_source_is_attempt_scoped_and_waits_for_a_durable_outcome(self):
        reader = MacReceiptReader(self.owner.read_receipts, enabled=True, clock=lambda: 10)
        with self.assertRaises(OSError):
            reader(dict(self.binding, attempt=2), 15)
        reservation = self.owner.reserve(self.scope, "companion.eda.doc_api", {"class_name": "Fixture"})
        with self.assertRaises(OSError):
            reader(self.binding, 15)
        receipt = self.owner.finish(self.scope, reservation, self.tool())
        self.assertEqual(reader(self.binding, 15)["calls"], [receipt["call"]])

        source = Mock(return_value=[receipt])
        expired = MacReceiptReader(source, enabled=True, clock=Mock(side_effect=(10, 15)))
        self.assertIsNone(expired(self.binding, 15))
        source.assert_called_once_with(self.scope)

    def test_scoped_health_has_a_receipt_without_using_the_eda_editor(self):
        output = self.guard.invoke(self.scope, "companion.health", {}, lambda: {"status": "degraded"})
        self.assertEqual(output["d004_receipt"]["call"]["status"], "local_error")
        self.assertIsNone(output["d004_receipt"]["call"]["exit_code"])


class PrivateGitHubTests(unittest.TestCase):
    path = "outbox/b/FIXTURE-001/attempt-1.json"

    def setUp(self):
        self.api = GitHub(self.path)
        self.adapter = PrivateGitHubOutbox(REPO, BRANCH, "fixture", enabled=True, api=self.api)

    def test_disabled_invalid_and_public_target_never_write(self):
        api = Mock()
        disabled = PrivateGitHubOutbox(REPO, BRANCH, "fixture", api=api)
        with self.assertRaises(OSError):
            disabled.read(self.path)
        api.assert_not_called()
        with self.assertRaises(OSError):
            self.adapter.create("inbox/test.json", b"{}")
        self.api.private = False
        with self.assertRaises(OSError):
            self.adapter.create(self.path, b"{}")
        self.assertEqual(self.api.writes, [])

    def test_wrong_branch_and_incomplete_tree_are_not_reported_missing(self):
        self.api.branch = "main"
        with self.assertRaises(OSError):
            self.adapter.read(self.path)
        self.api.branch = BRANCH
        self.api.truncated = True
        with self.assertRaises(OSError):
            self.adapter.read(self.path)
        self.assertEqual(self.api.writes, [])

    def test_create_only_and_exact_pinned_read(self):
        self.assertIsNone(self.adapter.read(self.path))
        self.adapter.create(self.path, b"first")
        with self.assertRaises(OSError):
            self.adapter.create(self.path, b"second")
        self.assertEqual(self.adapter.read(self.path), b"first")
        self.assertTrue(all("sha" not in body for body in self.api.writes))

    def test_symlink_tree_entry_and_bytes_that_disagree_with_git_blob_are_rejected(self):
        self.api.wire = b"first"
        self.api.file_mode = "120000"
        with self.assertRaises(OSError):
            self.adapter.read(self.path)
        self.api.file_mode = "100644"

        def bad(method, endpoint, payload):
            report = self.api(method, endpoint, payload)
            if "/contents/" in endpoint:
                report["content"] = "b3RoZXI="
            return report

        adapter = PrivateGitHubOutbox(REPO, BRANCH, "fixture", enabled=True, api=bad)
        with self.assertRaises(OSError):
            adapter.read(self.path)
