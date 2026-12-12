import unittest
from unittest.mock import Mock, patch

from mac_companion import delivery, supervisor
from mac_orchestrator.b_runtime import dispatch_once
from tests.blackbox import test_bootstrap_scheduling


class DispatchAvailabilityWhiteboxTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_bootstrap_scheduling.BootstrapSchedulingContractTests()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.submit = Mock(side_effect=self.fixture.verified)

    def run_selected(self, **options):
        return self.fixture.run_selected(self.submit, **options)

    def test_preflight_rejects_bad_observations_and_expiry(self):
        with patch.object(delivery, "claim_next") as claim:
            self.assertEqual(self.run_selected(availability=lambda: "unknown")["code"],
                             "INVALID_AVAILABILITY_OBSERVATION")
            self.assertEqual(self.run_selected(availability=Mock(side_effect=OSError("fixture")))["code"],
                             "BOOTSTRAP_PREFLIGHT_FAILED")

            def expire():
                self.fixture.now = 1200
                return "AUTH_UNAVAILABLE"

            self.assertEqual(self.run_selected(availability=expire)["code"], "MANIFEST_EXPIRED")
            claim.assert_not_called()
        self.submit.assert_not_called()

    def test_pending_write_refuses_wrong_digest_and_postclaim_row(self):
        fixture = self.fixture
        key = dict(message_id=fixture.target_message, transport="chatgpt.ui", reason="AUTH_UNAVAILABLE",
                   now=fixture.now)
        self.assertFalse(delivery.record_pending_reason(fixture.messages, **key, expected_payload_sha256="0" * 64))
        row = delivery.get_delivery(fixture.messages, fixture.target_message)
        self.assertEqual(self.run_selected(availability=lambda: "QUOTA_EXHAUSTED")["status"], "queued")
        self.assertEqual(delivery.get_delivery(fixture.messages, fixture.target_message)["last_error_code"],
                         "QUOTA_EXHAUSTED")
        claim = delivery.claim_next(fixture.messages, transport="chatgpt.ui",
                                    target_message_id=fixture.target_message,
                                    expected_payload_sha256=row["payload_sha256"], now=fixture.now)
        delivery.mark_ambiguous(fixture.messages, message_id=fixture.target_message, attempt=claim["attempt"],
                                now=fixture.now)
        self.assertEqual(self.run_selected(availability=lambda: "AUTH_UNAVAILABLE")["code"],
                         "EXACT_MESSAGE_NOT_AVAILABLE")
        self.assertEqual(delivery.get_delivery(fixture.messages, fixture.target_message)["status"], "unknown")
        self.submit.assert_not_called()

    def test_observed_recovery_follows_single_existing_claim_and_delivery(self):
        self.assertEqual(self.run_selected(availability=lambda: "AUTH_UNAVAILABLE")["status"], "queued")
        self.assertEqual(self.run_selected(availability=lambda: "available")["status"], "delivered")
        self.assertEqual(self.run_selected(availability=lambda: "available")["code"], "TASK_NOT_FIRST_READY")
        self.submit.assert_called_once()

    def test_postclaim_unclassified_not_sent_preserves_old_recovery(self):
        self.submit.side_effect = None
        self.submit.return_value = {"schema_version": "1", "outcome": "not_sent"}
        result = self.run_selected(availability=lambda: "available")
        self.assertEqual(result["code"], "NO_EFFECT_CONFIRMED")
        fixture = self.fixture
        self.assertEqual(supervisor.get_task(fixture.tasks, "SELECTED-001")["attempt_count"], 1)
        self.assertEqual(delivery.get_delivery(fixture.messages, fixture.target_message)["status"], "failed")
        self.submit.assert_called_once()

    def test_claim_failure_and_manifest_validation_keep_their_existing_results(self):
        self.assertEqual(self.run_selected(manifest=None)["code"], "INVALID_MANIFEST")
        with patch.object(delivery, "claim_next", side_effect=OSError("fixture")):
            self.assertEqual(self.run_selected()["code"], "MESSAGE_CLAIM_UNCERTAIN")
        with patch.object(supervisor, "claim_next", side_effect=OSError("fixture")):
            self.assertEqual(self.run_selected()["code"], "TASK_CLAIM_UNCERTAIN")
        self.submit.assert_not_called()

    def test_b_runtime_passes_only_the_explicit_adapter_and_observation(self):
        fixture = self.fixture
        observe = Mock(return_value="AUTH_UNAVAILABLE")
        adapter = Mock()
        with patch("mac_orchestrator.b_runtime.dispatch_bootstrap_once", return_value={"status": "queued"}) as inner:
            result = dispatch_once(fixture.tasks, fixture.messages, fixture.sessions, task_id="SELECTED-001",
                                   builder_id="fixture-builder", workspace_id="fixture-workspace",
                                   enabled=True, fetch_pending=lambda: [fixture.target], submit=adapter,
                                   availability=observe, clock=lambda: fixture.now)
        self.assertEqual(result["status"], "queued")
        inner.assert_called_once()
        call = inner.call_args.kwargs
        self.assertIs(call["availability"], observe)
        self.assertIs(call["manifest"], fixture.target)
        adapter.assert_not_called()
        call["submit"](task_id="SELECTED-001")
        adapter.assert_called_once_with(task_id="SELECTED-001", attempt=1,
                                        manifest_sha256=fixture.target.manifest_sha256,
                                        source_commit_sha=fixture.target.source_commit_sha)
