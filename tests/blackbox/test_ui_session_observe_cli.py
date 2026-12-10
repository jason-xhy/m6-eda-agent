"""Black-box CLI contract tests for the read-only session observer."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class SessionObserveCLIContractTests(unittest.TestCase):
    def test_ssh_session_refuses_before_any_ui_access(self):
        env = dict(os.environ, SSH_TTY="fixture")
        process = subprocess.run(
            [sys.executable, "-m", "mac_orchestrator.ui_session_observe"],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(process.returncode, 2, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["status"], "gui_session_required")
        self.assertFalse(result["session_ref_verified"])
        self.assertFalse(result["prompt_submitted"])
        self.assertFalse(result["api_call_made"])
        self.assertFalse(result["ui_action_performed"])


if __name__ == "__main__":
    unittest.main()
