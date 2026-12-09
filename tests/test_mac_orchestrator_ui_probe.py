import os
import subprocess
import unittest
from unittest.mock import Mock, patch

from mac_orchestrator.ui_probe import _APPLESCRIPT, main, parse_probe_output, probe_chatgpt_ui


class ChatGPTUIProbeTests(unittest.TestCase):
    def test_parses_new_chat_menu_item_and_shortcut(self):
        result = parse_probe_output(
            "status=ok\nchatgpt_process=ChatGPT\nchatgpt_frontmost=true\n"
            "frontmost_app=ChatGPT\nwindow_count=1\nmenu=File\n"
            "item=File|New Chat|n|1048576\n"
        )
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["chatgpt_frontmost"])
        self.assertEqual(result["new_chat_candidates"][0]["shortcut_key"], "n")

    def test_no_chatgpt_process(self):
        result = parse_probe_output("status=not_running\nfrontmost_app=Terminal\n")
        self.assertEqual(result["status"], "not_running")
        self.assertEqual(result["frontmost_app"], "Terminal")

    def test_probe_is_read_only(self):
        lowered = _APPLESCRIPT.lower()
        self.assertNotIn("keystroke", lowered)
        self.assertNotIn("key code", lowered)
        self.assertNotIn("click ", lowered)
        self.assertNotIn("set value", lowered)
        self.assertNotIn("activate", lowered)

    @patch("mac_orchestrator.ui_probe.shutil.which", return_value="/usr/bin/osascript")
    @patch("mac_orchestrator.ui_probe.subprocess.run")
    def test_probe_uses_fixed_script_without_shell(self, run, _which):
        run.return_value = Mock(returncode=0, stdout="status=not_running", stderr="")
        result = probe_chatgpt_ui()
        self.assertEqual(result["status"], "not_running")
        args, kwargs = run.call_args
        self.assertEqual(args[0][0], "/usr/bin/osascript")
        self.assertEqual(args[0][1], "-e")
        self.assertFalse(kwargs["shell"])
        self.assertEqual(kwargs["cwd"], "/")

    @patch("mac_orchestrator.ui_probe.shutil.which", return_value="/usr/bin/osascript")
    @patch("mac_orchestrator.ui_probe.subprocess.run")
    def test_timeout_returns_diagnostic(self, run, _which):
        run.side_effect = subprocess.TimeoutExpired("osascript", 8)
        self.assertEqual(probe_chatgpt_ui()["status"], "timeout")

    @patch("mac_orchestrator.ui_probe.shutil.which", return_value="/usr/bin/osascript")
    @patch("mac_orchestrator.ui_probe.subprocess.run")
    def test_missing_menu_marks_partial(self, run, _which):
        run.return_value = Mock(returncode=0, stdout="status=ok\nmenu_error=permission denied", stderr="")
        self.assertEqual(probe_chatgpt_ui()["status"], "partial")

    @patch("mac_orchestrator.ui_probe.shutil.which", return_value="/usr/bin/osascript")
    @patch("mac_orchestrator.ui_probe.subprocess.run")
    def test_empty_output_is_not_success(self, run, _which):
        run.return_value = Mock(returncode=0, stdout="", stderr="")
        self.assertEqual(probe_chatgpt_ui()["status"], "invalid_output")

    @patch("mac_orchestrator.ui_probe.probe_chatgpt_ui", return_value={"status": "timeout"})
    @patch("builtins.print")
    def test_main_reports_ssh_and_nonzero_exit(self, printer, _probe):
        with patch.dict(os.environ, {"SSH_CONNECTION": "test"}, clear=True):
            self.assertEqual(main(), 2)
        self.assertIn('"ssh_session": true', printer.call_args.args[0])
        self.assertTrue(printer.call_args.kwargs["flush"])
