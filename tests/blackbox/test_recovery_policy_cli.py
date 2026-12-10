import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class RecoveryCLIContractTests(unittest.TestCase):
    def call(self, fault, effect, attempts):
        return subprocess.run([sys.executable, "-m", "mac_companion.recovery_policy",
                               "--fault", fault, "--effect", effect, "--attempts", str(attempts)],
                              cwd=ROOT, capture_output=True, text=True, timeout=5)

    def test_syntax_error_preflight_repair(self):
        p = self.call("syntax_error", "not_started", 1)
        self.assertEqual(p.returncode, 0, p.stderr)
        result = json.loads(p.stdout)
        self.assertEqual(result["action"], "repair_candidate")
        self.assertFalse(result["execution_authorized"])
        self.assertTrue(result["requires_fresh_tests"])

    def test_unknown_effect_never_replays(self):
        p = self.call("confirmed_non_delivery", "unknown", 3)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["action"], "reconcile_before_retry")

    def test_retry_budget_exhausted(self):
        p = self.call("transient_read", "confirmed_no_effect", 3)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["action"], "retry_budget_exhausted")

    def test_invalid_attempt_fails_closed(self):
        p = self.call("syntax_error", "not_started", 0)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(p.stdout, "")
