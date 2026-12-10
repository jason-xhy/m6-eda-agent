"""SSH launcher public CLI contracts in an isolated non-Mac fixture."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class SSHRuntimeContractTests(unittest.TestCase):
    def cli(self, *args):
        with tempfile.TemporaryDirectory() as home:
            p = subprocess.run([sys.executable, "-m", "mac_companion.ssh_runtime", *args],
                               cwd=ROOT, env=dict(os.environ, HOME=home, SSH_TTY="fixture"),
                               capture_output=True, text=True, timeout=15)
            self.assertFalse((Path(home) / "Library").exists())
            return p

    def test_unsupported_platform_or_no_gui_fails_closed(self):
        if sys.platform == "darwin":
            self.skipTest("requires a non-Mac test runner")
        for option in ("--status", "--confirm-readonly"):
            p = self.cli(option)
            self.assertEqual(p.returncode, 2)
            self.assertEqual(json.loads(p.stdout)["reason"], "MACOS_REQUIRED")

    def test_explicit_mode_and_bounded_wait(self):
        self.assertEqual(self.cli().returncode, 2)
        p = self.cli("--confirm-readonly", "--wait-seconds", "0")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(json.loads(p.stdout)["reason"], "INVALID_WAIT")
        help_text = self.cli("--help")
        self.assertEqual(help_text.returncode, 0)
        self.assertIn("--confirm-readonly", help_text.stdout)
        self.assertIn("--status", help_text.stdout)


    def test_recovery_and_degraded_modes_require_start_consent(self):
        for flag in ("--recover-blocked", "--allow-bridge-degraded"):
            p = self.cli("--status", flag)
            self.assertEqual(p.returncode, 2)
            self.assertIn("require --confirm-readonly", p.stderr)
