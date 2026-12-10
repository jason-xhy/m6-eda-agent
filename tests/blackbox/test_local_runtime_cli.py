"""External process tests: no Mac, EDA, GitHub or model calls are made."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class LocalRuntimeCLIContractTests(unittest.TestCase):
    def cli(self, *args):
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run(
                [sys.executable, "-m", "mac_companion.local_runtime", *args],
                cwd=ROOT, env=dict(os.environ, HOME=home, SSH_TTY="fixture"),
                capture_output=True, text=True, timeout=10)
            self.assertFalse((Path(home) / "Library").exists())
            return result

    def test_requires_explicit_mode(self):
        result = self.cli()
        self.assertEqual(result.returncode, 2)

    def test_unsupported_or_ssh_environment_blocks_without_install(self):
        for mode in ("--check", "--confirm-readonly"):
            result = self.cli(mode)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn(json.loads(result.stdout)["reason"],
                          ("MACOS_REQUIRED", "NON_ROOT_USER_REQUIRED",
                           "LOCAL_GUI_TERMINAL_REQUIRED"))

    def test_help_documents_read_only_and_no_persistent_install(self):
        result = self.cli("--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("--confirm-readonly", result.stdout)
        self.assertIn("--check", result.stdout)


    def test_single_start_command_does_all_checks_and_fails_closed(self):
        result = self.cli("--confirm-readonly", "--prepare-local")
        self.assertEqual(result.returncode, 2)
        data = json.loads(result.stdout)
        self.assertEqual(data["checks"]["environment"], data["reason"])
        self.assertNotIn("workers", data)

    def test_check_only_cannot_prepare_or_launch(self):
        result = self.cli("--check", "--prepare-local")
        self.assertEqual(result.returncode, 2)
        self.assertIn("requires --confirm-readonly", result.stderr)
