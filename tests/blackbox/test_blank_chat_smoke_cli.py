"""External CLI tests with no GUI action and no model invocation."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class BlankChatSmokeCLIContract(unittest.TestCase):
    def call(self, *args):
        return subprocess.run([sys.executable, "-m", "mac_orchestrator.ui_create_chat", *args],
                              cwd=ROOT, env=dict(os.environ, SSH_TTY="fixture"),
                              capture_output=True, text=True, timeout=5)

    def test_unconfirmed_action_does_not_start(self):
        for args, status in (((), "confirmation_required"), (("--confirm",), "chat_mode_confirmation_required")):
            p = self.call(*args)
            self.assertEqual(p.returncode, 2, p.stderr)
            result = json.loads(p.stdout)
            self.assertEqual(result["status"], status)
            self.assertEqual(result["blank_chat_effect"], "not_started")

    def test_ssh_refused_even_with_both_flags(self):
        p = self.call("--confirm", "--chat-mode-confirmed")
        self.assertEqual(p.returncode, 2, p.stderr)
        result = json.loads(p.stdout)
        self.assertEqual(result["status"], "gui_session_required")
        self.assertEqual(result["blank_chat_effect"], "not_started")
        self.assertFalse(result["model_request_sent"])
