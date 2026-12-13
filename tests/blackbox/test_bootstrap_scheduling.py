"""Real disposable-store test of the first bootstrap scheduling step.

All ChatGPT observations are explicit local fixtures; no GUI or model is used.
"""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from mac_companion import delivery, supervisor
from mac_orchestrator.chat_dispatch import enqueue_ready_task
from mac_orchestrator.dispatch_once import dispatch_bootstrap_once
from mac_orchestrator.github_inbox import PendingTask
from mac_orchestrator.registry import get_session
from mac_orchestrator.session_delivery import reconcile_local_bootstrap
from mac_orchestrator.supervisor_intake import import_cloud_task
from mac_orchestrator.task import parse_cloud_task


def stamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


class BootstrapSchedulingContractTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.tasks = root / "tasks" / "supervisor.db"
        self.messages = root / "messages" / "delivery.db"
        self.sessions = root / "sessions" / "registry.db"
        self.now = 1001
        # Make the unrelated task and message older than the selected ones.
        self.other, self.other_message = self.add("UNRELATED-001", 998)
        self.target, self.target_message = self.add("SELECTED-001", 999)

    def add(self, task_id, queue_time):
        raw = json.dumps({
            "schema_version": "1", "task_id": task_id, "title": "Synthetic task",
            "session_backend": "chatgpt_ui", "mode": "read_only",
            "repository": "jason-xhy/m6-eda-agent", "branch": "eda/h001-readonly-integration",
            "objective": "Inspect a synthetic fixture.", "acceptance_criteria": ["Bounded evidence"],
            "allowed_tools": ["companion.health"], "max_runtime_minutes": 1, "max_tool_calls": 5,
            "created_at": stamp(990), "expires_at": stamp(1200), "requested_by_commit": "a"*40,
        }).encode()
        task, digest = parse_cloud_task(raw, now=datetime.fromtimestamp(1000, timezone.utc))
        observed = PendingTask(task, digest, "b"*40, "c"*40,
                               "inbox/" + task_id + ".json", raw_manifest=raw)
        import_cloud_task(self.tasks, task=task, manifest_sha256=digest, source_commit_sha="b"*40)
        result = enqueue_ready_task(self.tasks, self.messages, task_id=task_id, now=queue_time)
        return observed, result["message_id"]

    def run_selected(self, adapter, **kwargs):
        options = dict(manifest=self.target, builder_id="fixture-builder",
                       workspace_id="fixture-workspace", submit=adapter, clock=lambda: self.now)
        options.update(kwargs)
        return dispatch_bootstrap_once(self.tasks, self.messages, self.sessions, **options)

    def verified(self, **request):
        self.assertEqual(request["task_id"], "SELECTED-001")
        self.assertEqual(request["message_id"], self.target_message)
        self.assertEqual(request["deadline"], self.now + 60)  # task runtime limit
        self.assertEqual(get_session(self.sessions, "SELECTED-001")["session_state"], "creating")
        return {"schema_version": "1", "outcome": "verified", "session_ref": "fixture-chat",
                "message_id": request["message_id"],
                "prompt_sha256": hashlib.sha256(request["prompt"].encode()).hexdigest()}

    def assert_other_unchanged(self):
        self.assertEqual(supervisor.get_task(self.tasks, "UNRELATED-001")["status"], "ready")
        self.assertEqual(delivery.get_delivery(self.messages, self.other_message)["status"], "pending")
        self.assertIsNone(get_session(self.sessions, "UNRELATED-001"))

    def test_exact_pair_and_session_receipt_without_fallback(self):
        adapter = Mock(side_effect=self.verified)
        self.assertEqual(self.run_selected(adapter)["status"], "delivered")
        self.assertEqual(supervisor.get_task(self.tasks, "SELECTED-001")["status"], "running")
        self.assertEqual(delivery.get_delivery(self.messages, self.target_message)["status"], "delivered")
        self.assertEqual(get_session(self.sessions, "SELECTED-001")["session_state"], "bound")
        self.assertEqual(self.run_selected(adapter)["status"], "skipped")
        adapter.assert_called_once()
        self.assert_other_unchanged()

    def test_unavailable_first_send_stays_queued_until_observed_available(self):
        fallback = {name: Mock() for name in ("API", "Work", "Codex")}
        for index, reason in enumerate(("AUTH_UNAVAILABLE", "QUOTA_EXHAUSTED")):
            with self.subTest(reason=reason):
                task_id = f"AVAILABILITY-{index}"
                manifest, message_id = self.add(task_id, 999)

                def verified(**request):
                    self.assertEqual((request["task_id"], request["message_id"]), (task_id, message_id))
                    return {"schema_version": "1", "outcome": "verified", "session_ref": "local-fixture",
                            "message_id": message_id,
                            "prompt_sha256": hashlib.sha256(request["prompt"].encode()).hexdigest()}

                submit = Mock(side_effect=verified)
                availability = Mock(return_value=reason)
                for _ in range(2):
                    result = self.run_selected(submit, manifest=manifest, availability=availability)
                    self.assertEqual((result["status"], result["code"]), ("queued", reason))
                cold = subprocess.check_output([
                    sys.executable, "-B", "-c",
                    "import json, sys; from pathlib import Path; from mac_companion import delivery, supervisor; "
                    "from mac_orchestrator.registry import get_session; "
                    "print(json.dumps([supervisor.get_task(Path(sys.argv[1]),sys.argv[4],read_only=True), "
                    "delivery.get_delivery(Path(sys.argv[2]),sys.argv[5]), "
                    "get_session(Path(sys.argv[3]),sys.argv[4])]))",
                    str(self.tasks), str(self.messages), str(self.sessions), task_id, message_id,
                ], text=True)
                task, message, session = json.loads(cold)
                self.assertEqual((task["task_id"], task["status"], task["attempt_count"]),
                                 (task_id, "ready", 0))
                self.assertEqual((message["message_id"], message["status"], message["attempts"],
                                  message["last_error_code"]), (message_id, "pending", 0, reason))
                self.assertIsNone(session)
                submit.assert_not_called()
                availability.return_value = "available"
                self.assertEqual(self.run_selected(submit, manifest=manifest, availability=availability)
                                 ["code"], "VERIFIED_BOOTSTRAP_RECEIPT")
                self.assertEqual(self.run_selected(submit, manifest=manifest, availability=availability)
                                 ["code"], "TASK_NOT_FIRST_READY")
                submit.assert_called_once()
                delivered = delivery.get_delivery(self.messages, message_id)
                self.assertEqual((delivered["status"], delivered["attempts"], delivered["last_error_code"]),
                                 ("delivered", 1, None))
                self.assertEqual(get_session(self.sessions, task_id)["session_state"], "bound")
        for counter in fallback.values():
            counter.assert_not_called()
            counter("counter-positive-control")
            counter.assert_called_once_with("counter-positive-control")
        self.assert_other_unchanged()

    def test_local_cold_read_binds_exact_target_attempt_and_bytes(self):
        target = "local:fixture-chat"
        saved = {}

        def submit(**request):
            self.assertEqual(get_session(self.sessions, "SELECTED-001")["session_ref"], target)
            saved.update(session_ref=request["session_ref"], message_id=request["message_id"],
                         attempt=1, prompt_bytes=request["prompt"].encode("utf-8"))
            raise OSError("acknowledgement lost")

        adapter = Mock(side_effect=submit)
        self.assertEqual(self.run_selected(adapter, local_target=target)["status"], "unknown")

        def reconcile(read):
            return reconcile_local_bootstrap(self.tasks, self.messages, self.sessions,
                                             task_id="SELECTED-001", attempt=1, read=read)

        for changed in ({"session_ref": "local:other"}, {"attempt": 2}, {"prompt_bytes": b"other"}):
            self.assertEqual(reconcile(lambda **key: {**saved, **changed})["status"], "unknown")
        self.assertEqual(reconcile(Mock(side_effect=OSError))["status"], "unknown")
        self.assertEqual(delivery.get_delivery(self.messages, self.target_message)["status"], "unknown")
        self.assertEqual(get_session(self.sessions, "SELECTED-001")["session_state"], "unknown")
        with patch.object(delivery, "resolve_unknown", side_effect=delivery.DeliveryError("interrupted")):
            self.assertEqual(reconcile(lambda **key: saved)["status"], "unknown")
        self.assertEqual(get_session(self.sessions, "SELECTED-001")["session_state"], "bound")
        self.assertEqual(reconcile(lambda **key: saved)["status"], "delivered")
        unused = Mock()
        self.assertEqual(reconcile(unused)["status"], "delivered")
        unused.assert_not_called()
        adapter.assert_called_once()
        self.assert_other_unchanged()

    def test_unavailable_then_local_target_delivery_and_unknown_reconciliation(self):
        target = "local:combined-chat"
        saved = {}

        def submit(**request):
            self.assertEqual(request["session_ref"], target)
            self.assertEqual(get_session(self.sessions, "SELECTED-001")["session_ref"], target)
            saved.update(session_ref=request["session_ref"], message_id=request["message_id"],
                         attempt=1, prompt_bytes=request["prompt"].encode("utf-8"))
            raise OSError("acknowledgement lost")

        adapter = Mock(side_effect=submit)
        availability = Mock(return_value="QUOTA_EXHAUSTED")
        queued = self.run_selected(adapter, availability=availability, local_target=target)
        self.assertEqual((queued["status"], queued["code"]), ("queued", "QUOTA_EXHAUSTED"))
        self.assertEqual(supervisor.get_task(self.tasks, "SELECTED-001")["status"], "ready")
        self.assertEqual(delivery.get_delivery(self.messages, self.target_message)["status"], "pending")
        self.assertIsNone(get_session(self.sessions, "SELECTED-001"))
        adapter.assert_not_called()

        availability.return_value = "available"
        unknown = self.run_selected(adapter, availability=availability, local_target=target)
        self.assertEqual(unknown["status"], "unknown")
        self.assertEqual(get_session(self.sessions, "SELECTED-001")["session_state"], "unknown")
        adapter.assert_called_once()

        reconciled_json = subprocess.check_output([
            sys.executable, "-B", "-c",
            "import base64, json, sys; from pathlib import Path; "
            "from mac_orchestrator.session_delivery import reconcile_local_bootstrap; "
            "saved = json.loads(sys.argv[4]); saved['prompt_bytes'] = base64.b64decode(saved['prompt_b64']); "
            "del saved['prompt_b64']; "
            "print(json.dumps(reconcile_local_bootstrap(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), "
            "task_id='SELECTED-001', attempt=1, read=lambda **k: saved)))",
            str(self.tasks), str(self.messages), str(self.sessions),
            json.dumps({
                "session_ref": saved["session_ref"],
                "message_id": saved["message_id"],
                "attempt": saved["attempt"],
                "prompt_b64": __import__("base64").b64encode(saved["prompt_bytes"]).decode("ascii"),
            }),
        ], text=True)
        reconciled = json.loads(reconciled_json)
        self.assertEqual(reconciled["status"], "delivered")
        self.assertEqual(get_session(self.sessions, "SELECTED-001")["session_state"], "bound")
        self.assertEqual(delivery.get_delivery(self.messages, self.target_message)["status"], "delivered")
        unused = Mock()
        self.assertEqual(reconcile_local_bootstrap(self.tasks, self.messages, self.sessions,
                                                   task_id="SELECTED-001", attempt=1, read=unused)["status"], "delivered")
        unused.assert_not_called()
        self.assert_other_unchanged()

    def test_unavailable_message_does_not_claim_task_or_unrelated_message(self):
        row = delivery.get_delivery(self.messages, self.target_message)
        delivery.claim_next(self.messages, transport="chatgpt.ui",
                            target_message_id=self.target_message,
                            expected_payload_sha256=row["payload_sha256"], now=self.now)
        adapter = Mock()
        self.assertEqual(self.run_selected(adapter)["code"], "EXACT_MESSAGE_NOT_AVAILABLE")
        self.assertEqual(supervisor.get_task(self.tasks, "SELECTED-001")["status"], "ready")
        adapter.assert_not_called()
        self.assert_other_unchanged()

    def test_expired_manifest_does_not_take_either_claim(self):
        self.now = 1200
        adapter = Mock()
        self.assertEqual(self.run_selected(adapter)["status"], "blocked")
        self.assertEqual(supervisor.get_task(self.tasks, "SELECTED-001")["status"], "ready")
        self.assertEqual(delivery.get_delivery(self.messages, self.target_message)["status"], "pending")
        adapter.assert_not_called()
        self.assert_other_unchanged()

    def test_task_claim_race_does_not_send_or_claim_other_task(self):
        adapter = Mock()
        original = supervisor.claim_next
        def cancellation(*args, **kwargs):
            supervisor.cancel_task(self.tasks, task_id="SELECTED-001", actor_id="operator")
            return original(*args, **kwargs)
        with patch.object(supervisor, "claim_next", side_effect=cancellation):
            self.assertEqual(self.run_selected(adapter)["code"], "EXACT_TASK_NOT_AVAILABLE")
        self.assertEqual(supervisor.get_task(self.tasks, "SELECTED-001")["status"], "cancelled")
        self.assertEqual(delivery.get_delivery(self.messages, self.target_message)["status"], "failed")
        adapter.assert_not_called()
        self.assert_other_unchanged()

    def test_uncertain_task_claim_is_left_for_watchdog_not_replayed(self):
        adapter = Mock()
        original = supervisor.claim_next
        def commit_then_disconnect(*args, **kwargs):
            original(*args, **kwargs)
            raise OSError("fixture lost acknowledgement")
        with patch.object(supervisor, "claim_next", side_effect=commit_then_disconnect):
            self.assertEqual(self.run_selected(adapter)["code"], "TASK_CLAIM_UNCERTAIN")
        self.assertEqual(supervisor.get_task(self.tasks, "SELECTED-001")["status"], "running")
        self.assertEqual(delivery.get_delivery(self.messages, self.target_message)["status"], "sending")
        self.assertEqual(supervisor.recover_expired_tasks(self.tasks, now=1300), ["SELECTED-001"])
        self.assertEqual(delivery.recover_expired_sends(self.messages, now=1300), [self.target_message])
        self.now = 1300
        self.assertEqual(self.run_selected(adapter)["status"], "skipped")
        adapter.assert_not_called()
        self.assert_other_unchanged()


if __name__ == "__main__":
    unittest.main()
