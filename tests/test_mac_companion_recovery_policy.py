import unittest

from mac_companion.recovery_policy import EFFECTS, FAULTS, MAX_ATTEMPTS, decide


class RecoveryPolicyTests(unittest.TestCase):
    def test_syntax_error_repairs_candidate_not_live_runtime(self):
        result = decide("syntax_error", "not_started", 1)
        self.assertEqual(result["action"], "repair_candidate")
        self.assertTrue(result["requires_fresh_tests"])
        self.assertFalse(result["execution_authorized"])

    def test_unknown_effect_overrides_every_fault_and_budget(self):
        for fault in FAULTS:
            for attempt in range(1, MAX_ATTEMPTS + 1):
                with self.subTest(fault=fault, attempt=attempt):
                    self.assertEqual(decide(fault, "unknown", attempt)["action"],
                                     "reconcile_before_retry")

    def test_confirmed_effect_is_verified_not_repeated(self):
        self.assertEqual(decide("transient_read", "effect_observed", 1)["action"],
                         "verify_existing_effect")

    def test_ambiguous_fault_never_retries_even_if_effect_claims_no_write(self):
        self.assertEqual(decide("ambiguous_delivery", "confirmed_no_effect", 1)["action"],
                         "reconcile_before_retry")

    def test_transient_and_confirmed_non_delivery_backoff(self):
        for fault in ("transient_read", "confirmed_non_delivery"):
            for attempt, delay in ((1, 30), (2, 60)):
                result = decide(fault, "confirmed_no_effect", attempt)
                self.assertEqual(result["action"], "bounded_retry")
                self.assertEqual(result["retry_after_seconds"], delay)
            self.assertEqual(decide(fault, "confirmed_no_effect", 3)["action"],
                             "retry_budget_exhausted")

    def test_authorization_failures_stop_regardless_of_budget(self):
        for fault in ("auth_required", "permission_denied", "quota_exhausted", "approval_required"):
            self.assertEqual(decide(fault, "not_started", 3)["action"], "wait_for_authorization")

    def test_verification_and_unexpected_failures_do_not_retry(self):
        self.assertEqual(decide("verification_failure", "not_started", 1)["action"],
                         "review_failed_verification")
        self.assertEqual(decide("unexpected_error", "not_started", 1)["action"], "review_required")

    def test_invalid_inputs(self):
        for fault, effect, attempts in (("arbitrary", "not_started", 1),
                ("syntax_error", "invented", 1), ("syntax_error", "not_started", True),
                ("syntax_error", "not_started", 0), ("syntax_error", "not_started", 4)):
            with self.subTest(fault=fault, effect=effect, attempts=attempts):
                with self.assertRaises(ValueError):
                    decide(fault, effect, attempts)

    def test_no_decision_grants_execution(self):
        for fault in FAULTS:
            for effect in EFFECTS:
                for attempt in range(1, MAX_ATTEMPTS + 1):
                    self.assertFalse(decide(fault, effect, attempt)["execution_authorized"])
