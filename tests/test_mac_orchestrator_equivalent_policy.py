"""Validation of the two authenticated D004 result format pairs."""
import hashlib
import json
import unittest
from copy import deepcopy

from mac_orchestrator.receipt_scope import digest
from mac_orchestrator.result_policy import PolicyError, verify_result
from tests.d004_policy_fixture import CALL, TOOL, fixture_binding, sign_fixture, verify_fixture


class EquivalentPolicyTests(unittest.TestCase):
    def setUp(self):
        self.task_id = "D004-FIXTURE-001"
        self.binding = fixture_binding(self.task_id)
        self.delivery_id = "a" * 64
        self.envelope = {"schema_version": "4", "binding": deepcopy(self.binding),
                         "delivery_id_sha256": self.delivery_id,
                         "calls": [dict(CALL, result_sha256="b" * 64)]}
        self.claims = {
            "schema_version": "3",
            "pre_send": {"binding": self.binding, "allowed_tools": [TOOL],
                         "max_tool_calls": 1, "execution_boundary": True,
                         "limits_and_cancellation": True},
            "post_run": {"delivery_id_sha256": self.delivery_id, "result_independent": True,
                         "isolated_operations_sha256": digest([])},
        }

    def verify(self, wire=None, *, digest_override=None):
        if wire is None:
            wire = json.dumps(self.envelope, sort_keys=True, separators=(",", ":")).encode()
        self.claims["post_run"]["result_sha256"] = digest_override or hashlib.sha256(wire).hexdigest()
        return verify_result(wire, sign_fixture(self.claims), task_id=self.task_id, attempt=1,
                             verify=verify_fixture)

    def test_authenticates_sanitized_full_result_without_native_digest_or_inventory(self):
        verified = self.verify()
        self.assertEqual(verified.binding, self.binding)
        self.assertEqual(verified.correlation, self.delivery_id)
        self.assertEqual(verified.proof_version, "3")
        self.assertEqual(verified.allowed_tools, {TOOL})
        self.assertEqual(verified.isolated_operations_sha256, digest([]))

    def test_rejects_unknown_versions_and_wrong_version_pair(self):
        for version in ("2", "9"):
            with self.subTest(proof_version=version), self.assertRaises(PolicyError):
                self.claims["schema_version"] = version
                self.verify()
        self.claims["schema_version"] = "3"
        for version in ("3", "9"):
            with self.subTest(result_version=version), self.assertRaises(PolicyError):
                self.envelope["schema_version"] = version
                self.verify()

    def test_rejects_missing_or_unverified_pre_send_controls_and_extra_operation_claims(self):
        for section_name, field in (
            ("pre_send", "execution_boundary"), ("pre_send", "limits_and_cancellation"),
            ("post_run", "result_independent"), ("post_run", "isolated_operations_sha256"),
        ):
            section = self.claims[section_name]
            original = section[field]
            for replacement in (False, 1, None):
                with self.subTest(field=field, value=replacement), self.assertRaises(PolicyError):
                    section[field] = replacement
                    self.verify()
            with self.subTest(field=field, value="missing"), self.assertRaises(PolicyError):
                del section[field]
                self.verify()
            section[field] = original

    def test_rejects_mismatched_digest_delivery_and_noncanonical_bytes(self):
        with self.assertRaises(PolicyError):
            self.verify(digest_override="0" * 64)
        with self.assertRaises(PolicyError):
            self.verify(json.dumps(self.envelope, indent=1).encode())
        self.claims["post_run"]["delivery_id_sha256"] = "0" * 64
        with self.assertRaises(PolicyError):
            self.verify()

    def test_rejects_bad_verification_binding_and_inconsistent_call_budget(self):
        self.claims["pre_send"]["binding"]["attempt"] = True
        with self.assertRaises(PolicyError):
            self.verify()
        self.binding["attempt"] = 1
        for budget in (0, True, 501):
            with self.subTest(budget=budget), self.assertRaises(PolicyError):
                self.claims["pre_send"]["max_tool_calls"] = budget
                self.verify()

    def test_requires_complete_call_digests_and_sanitized_authorized_calls(self):
        for patch in ({"result_sha256": None}, {"result_sha256": "bad"},
                      {"tool": "companion.health"}, {"raw": "unapproved result bytes"}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                self.envelope["calls"] = [dict(CALL, **patch)]
                self.verify()
        self.envelope["calls"] = []
        with self.assertRaises(ValueError):
            self.verify()
