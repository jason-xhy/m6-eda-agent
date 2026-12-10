"""Offline integration with real disposable state stores and an injected UI fixture."""
import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

from mac_companion import delivery, supervisor
from mac_orchestrator.chat_dispatch import enqueue_ready_task
from mac_orchestrator.github_inbox import PendingTask
from mac_orchestrator.registry import get_session
from mac_orchestrator.session_delivery import deliver_claimed_bootstrap
from mac_orchestrator.supervisor_intake import import_cloud_task
from mac_orchestrator.task import parse_cloud_task


def stamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


class BootstrapDeliveryContractTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.tasks = root / "tasks" / "supervisor.db"
        self.messages = root / "messages" / "delivery.db"
        self.sessions = root / "sessions" / "registry.db"
        raw = json.dumps({
            "schema_version": "1", "task_id": "BOOTSTRAP-001", "title": "Synthetic task",
            "session_backend": "chatgpt_ui", "mode": "read_only",
            "repository": "jason-xhy/m6-eda-agent", "branch": "eda/h001-readonly-integration",
            "objective": "Inspect a synthetic fixture.", "acceptance_criteria": ["Bounded evidence"],
            "allowed_tools": ["companion.health"], "max_runtime_minutes": 10, "max_tool_calls": 5,
            "created_at": stamp(990), "expires_at": stamp(1040), "requested_by_commit": "a"*40,
        }).encode()
        task, digest = parse_cloud_task(raw, now=datetime.fromtimestamp(1000, timezone.utc))
        self.manifest = PendingTask(task, digest, "b"*40, "c"*40,
                                    "inbox/BOOTSTRAP-001.json", raw_manifest=raw)
        import_cloud_task(self.tasks, task=task, manifest_sha256=digest, source_commit_sha="b"*40)
        enqueue_ready_task(self.tasks, self.messages, task_id=task["task_id"], now=1000)
        self.task = supervisor.claim_next(self.tasks, builder_id="fixture-builder",
                                          workspace_id="fixture-workspace", now=1000)
        self.message = delivery.claim_next(self.messages, transport="chatgpt.ui",
                                           now=1000, lease_seconds=120)

    def invoke(self, adapter, now=1001, **overrides):
        options = dict(task_claim=self.task, message=self.message, manifest=self.manifest,
                       submit=adapter, clock=lambda: now)
        options.update(overrides)
        return deliver_claimed_bootstrap(self.tasks, self.messages, self.sessions, **options)

    def receipt(self, **request):
        # This is only an adapter fixture; it never opens a real conversation.
        self.assertEqual(get_session(self.sessions, request["task_id"])["session_state"], "creating")
        self.assertEqual(delivery.get_delivery(self.messages, request["message_id"])["status"], "sending")
        self.assertEqual(request["deadline"], 1040)
        return {"schema_version": "1", "outcome": "verified", "session_ref": "fixture-chat-1",
                "message_id": request["message_id"],
                "prompt_sha256": hashlib.sha256(request["prompt"].encode()).hexdigest()}

    def test_verified_receipt_binds_session_and_acknowledges_without_completing_task(self):
        adapter = Mock(side_effect=self.receipt)
        result = self.invoke(adapter)
        self.assertEqual(result["status"], "delivered")
        self.assertEqual(get_session(self.sessions, "BOOTSTRAP-001")["session_state"], "bound")
        self.assertEqual(delivery.get_delivery(self.messages, self.message["message_id"])["status"], "delivered")
        self.assertEqual(supervisor.get_task(self.tasks, "BOOTSTRAP-001")["status"], "running")
        self.assertEqual(self.invoke(adapter)["status"], "blocked")
        adapter.assert_called_once()

    def test_adapter_exception_quarantines_both_without_replay(self):
        adapter = Mock(side_effect=RuntimeError("private-prompt"))
        result = self.invoke(adapter)
        self.assertEqual(result["status"], "unknown")
        self.assertNotIn("private-prompt", repr(result))
        self.assertEqual(get_session(self.sessions, "BOOTSTRAP-001")["session_state"], "unknown")
        self.assertEqual(delivery.get_delivery(self.messages, self.message["message_id"])["status"], "unknown")
        self.assertIsNone(delivery.claim_next(self.messages, transport="chatgpt.ui", now=1200))
        self.invoke(adapter)
        adapter.assert_called_once()

    def test_expired_manifest_stops_before_adapter_or_session(self):
        adapter = Mock()
        self.assertEqual(self.invoke(adapter, now=1040)["code"], "BOOTSTRAP_PREFLIGHT_FAILED")
        adapter.assert_not_called()
        self.assertIsNone(get_session(self.sessions, "BOOTSTRAP-001"))
        self.assertEqual(delivery.get_delivery(self.messages, self.message["message_id"])["status"], "failed")

    def test_proven_no_effect_never_autoretries(self):
        adapter = Mock(return_value={"schema_version": "1", "outcome": "not_sent"})
        result = self.invoke(adapter)
        self.assertEqual(result["code"], "NO_EFFECT_CONFIRMED")
        self.assertEqual(get_session(self.sessions, "BOOTSTRAP-001")["session_state"], "blocked")
        self.assertEqual(delivery.get_delivery(self.messages, self.message["message_id"])["status"], "failed")
        self.assertIsNone(delivery.claim_next(self.messages, transport="chatgpt.ui", now=1200))
        adapter.assert_called_once()

    def test_mutated_manifest_cannot_extend_expiry_or_change_scope(self):
        adapter = Mock()
        altered = replace(self.manifest, task={**self.manifest.task, "expires_at": stamp(2000)})
        self.assertEqual(self.invoke(adapter, manifest=altered)["code"], "BOOTSTRAP_PREFLIGHT_FAILED")
        adapter.assert_not_called()

    def test_wrong_workspace_claim_never_invokes_adapter(self):
        adapter = Mock()
        wrong = {**self.task, "workspace_id": "wrong-workspace"}
        self.assertEqual(self.invoke(adapter, task_claim=wrong)["code"], "BOOTSTRAP_PREFLIGHT_FAILED")
        adapter.assert_not_called()

    def test_menu_click_is_not_a_delivery_receipt(self):
        adapter = Mock(return_value={"schema_version": "1", "outcome": "menu_item_clicked"})
        self.assertEqual(self.invoke(adapter)["status"], "unknown")
        self.assertEqual(delivery.get_delivery(self.messages, self.message["message_id"])["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
