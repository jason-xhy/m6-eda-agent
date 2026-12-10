"""Fault injection at the session/delivery persistence boundary."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mac_companion import delivery
from mac_orchestrator import session_delivery as b


class BootstrapDeliveryFaultTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.tasks, self.messages, self.sessions = (root / x for x in ("tasks", "messages", "sessions"))
        self.task = {"task_id": "FIXTURE-001"}
        self.manifest = Mock(manifest_sha256="a"*64)
        self.message = {"message_id": "fixture-message", "attempt": 1,
                        "payload": {"prompt": "synthetic"}}
        self.adapter = Mock(return_value={"schema_version": "1", "outcome": "verified",
                           "session_ref": "fixture-session", "message_id": "fixture-message",
                           "prompt_sha256": hashlib.sha256(b"synthetic").hexdigest()})
        self._mock("_check_message")
        self.context = self._mock("_context", return_value=200)
        self._mock("claim_session", return_value=True)
        self.session = self._mock("get_session", return_value={"session_state": "registered"})
        self.transition = self._mock("transition_session")
        self.ack = self._delivery_mock("acknowledge")
        self.unknown = self._delivery_mock("mark_ambiguous")
        self.reject = self._delivery_mock("retry_definite_failure")

    def _mock(self, name, **kwargs):
        p = patch.object(b, name, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def _delivery_mock(self, name):
        p = patch.object(b.delivery, name)
        self.addCleanup(p.stop)
        return p.start()

    def invoke(self):
        return b.deliver_claimed_bootstrap(self.tasks, self.messages, self.sessions,
                                          task_claim=self.task, message=self.message,
                                          manifest=self.manifest, submit=self.adapter,
                                          clock=lambda: 100)

    def test_no_reentry_into_existing_session(self):
        for state in ("creating", "created", "bound", "unknown", "blocked", "closed"):
            with self.subTest(state=state):
                self.session.return_value = {"session_state": state}
                self.assertEqual(self.invoke()["code"], "SESSION_RECONCILIATION_REQUIRED")
        self.adapter.assert_not_called()
        self.transition.assert_not_called()
        self.reject.assert_not_called()
        self.unknown.assert_not_called()

    def test_lost_reservation_does_not_mutate_another_workers_delivery(self):
        self.transition.side_effect = b.OrchestratorTaskError("conflicting state")
        self.assertEqual(self.invoke()["code"], "SESSION_RESERVATION_FAILED")
        self.adapter.assert_not_called()
        self.ack.assert_not_called()
        self.reject.assert_not_called()
        self.unknown.assert_not_called()

    def test_claim_change_after_reservation_never_sends(self):
        self.context.side_effect = [200, delivery.DeliveryError("expired")]
        self.session.return_value = {"session_state": "creating"}
        # First observation must permit initial reservation.
        self.session.side_effect = [{"session_state": "registered"}, {"session_state": "creating"}]
        self.assertEqual(self.invoke()["code"], "CLAIM_CHANGED_BEFORE_SEND")
        self.adapter.assert_not_called()
        self.unknown.assert_called_once()
        self.ack.assert_not_called()

    def test_mismatched_receipt_is_never_acked(self):
        self.adapter.return_value["prompt_sha256"] = "f"*64
        self.session.side_effect = [{"session_state": "registered"}, {"session_state": "creating"}]
        self.assertEqual(self.invoke()["code"], "SEND_RECEIPT_UNVERIFIED")
        self.adapter.assert_called_once()
        self.ack.assert_not_called()
        self.unknown.assert_called_once()

    def test_persistence_failure_after_submit_is_ambiguous(self):
        self.ack.side_effect = delivery.DeliveryError("expired")
        self.unknown.side_effect = delivery.DeliveryError("expired")
        self.session.side_effect = [{"session_state": "registered"}, {"session_state": "bound"}]
        result = self.invoke()
        self.assertEqual(result["status"], "recovery_required")
        self.assertEqual(result["code"], "SEND_RECEIPT_PERSISTENCE_FAILED")
        self.adapter.assert_called_once()
        self.reject.assert_not_called()

    def test_preflight_error_is_definite_no_send(self):
        self.context.side_effect = b.OrchestratorTaskError("private details")
        result = self.invoke()
        self.assertEqual(result["code"], "BOOTSTRAP_PREFLIGHT_FAILED")
        self.assertNotIn("private", repr(result))
        self.adapter.assert_not_called()
        self.assertEqual(self.reject.call_args.kwargs["max_attempts"], 1)

    def test_no_default_adapter_and_distinct_stores(self):
        with self.assertRaises(ValueError):
            b.deliver_claimed_bootstrap(self.tasks, self.messages, self.tasks,
                                        task_claim=self.task, message=self.message,
                                        manifest=self.manifest, submit=self.adapter)
        self.adapter.assert_not_called()


if __name__ == "__main__":
    unittest.main()
