import os
import subprocess
import unittest
from unittest.mock import Mock, patch

from mac_orchestrator.ui_probe import SCHEMA_VERSION, _APPLESCRIPT, main, parse_probe_output, probe_chatgpt_ui


class ChatGPTUIProbeTests(unittest.TestCase):
    def test_parses_safe_new_chat_metadata_without_shortcut_or_other_menu_items(self):
        result = parse_probe_output(
            "status=ok\nchatgpt_process_present=true\nchatgpt_frontmost=false\n"
            "window_count=1\nmenu=File\nnew_chat_available=true\n"
            "chat_mode=unknown\nitem=ChatGPT|Log Out Alice|q|0\n"
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["schema_version"], SCHEMA_VERSION)
        self.assertFalse(result["chatgpt_frontmost"])
        self.assertEqual(result["window_count"], 1)
        self.assertTrue(result["new_chat_available"])
        self.assertEqual(result["chat_mode"], "unknown")
        self.assertNotIn("items", result)
        self.assertNotIn("Alice", repr(result))
        self.assertNotIn("shortcut", repr(result))

    def test_no_chatgpt_process(self):
        result = parse_probe_output("status=not_running\n")
        self.assertEqual(result["status"], "not_running")
        self.assertEqual(result["schema_version"], SCHEMA_VERSION)
        self.assertFalse(result["chatgpt_process_present"])

    def test_ambiguous_multiple_processes_fails_closed(self):
        result = parse_probe_output("status=ambiguous_process\n")
        self.assertEqual(result["status"], "ambiguous_process")

    def test_missing_new_chat_is_partial(self):
        result = parse_probe_output(
            "status=ok\nchatgpt_process_present=true\nchatgpt_frontmost=true\n"
            "window_count=1\nmenu=File\nnew_chat_available=false\n"
        )
        self.assertEqual(result["status"], "partial")
        self.assertFalse(result["new_chat_available"])

    def test_chat_mode_is_never_inferred(self):
        result = parse_probe_output(
            "status=ok\nchatgpt_process_present=true\nchatgpt_frontmost=true\n"
            "window_count=2\nmenu=File\nnew_chat_available=true\nchat_mode=Chat\n"
        )
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["window_count"], 2)
        self.assertEqual(result["chat_mode"], "unknown")

    def test_rejects_invalid_window_count(self):
        result = parse_probe_output(
            "status=ok\nchatgpt_process_present=true\nchatgpt_frontmost=true\n"
            "window_count=-1\nmenu=File\nnew_chat_available=true\n"
        )
        self.assertEqual(result["status"], "invalid_output")

    def test_rejects_oversized_output(self):
        limit_result = parse_probe_output("x" * 5000)
        self.assertEqual(limit_result["error_code"], "OUTPUT_LIMIT")
        self.assertEqual(limit_result["schema_version"], SCHEMA_VERSION)

    def test_probe_script_is_read_only_and_does_not_collect_all_menu_items(self):
        lowered = _APPLESCRIPT.lower()
        for forbidden in ("keystroke", "key code", "click ", "set value", "activate", "clipboard"):
            self.assertNotIn(forbidden, lowered)
        self.assertIn('every application process whose name is "chatgpt"', lowered)
        self.assertIn('itemname is not missing value and itemname is "new chat"', lowered)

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
        self.assertNotIn("DISPLAY", kwargs["env"])

    @patch("mac_orchestrator.ui_probe.shutil.which", return_value="/usr/bin/osascript")
    @patch("mac_orchestrator.ui_probe.subprocess.run")
    def test_timeout_returns_generic_diagnostic(self, run, _which):
        run.side_effect = subprocess.TimeoutExpired("osascript", 8)
        self.assertEqual(probe_chatgpt_ui()["error_code"], "AX_TIMEOUT")

    @patch("mac_orchestrator.ui_probe.shutil.which", return_value="/usr/bin/osascript")
    @patch("mac_orchestrator.ui_probe.subprocess.run")
    def test_nonzero_exit_does_not_leak_stderr(self, run, _which):
        run.return_value = Mock(returncode=1, stdout="", stderr="private account name")
        result = probe_chatgpt_ui()
        self.assertEqual(result["status"], "accessibility_error")
        self.assertNotIn("private", repr(result))

    @patch("mac_orchestrator.ui_probe.shutil.which", return_value=None)
    def test_missing_osascript(self, _which):
        result = probe_chatgpt_ui()
        self.assertEqual(result["error_code"], "OSASCRIPT_NOT_FOUND")
        self.assertEqual(result["schema_version"], SCHEMA_VERSION)

    def test_invalid_timeout(self):
        result = probe_chatgpt_ui(timeout=0)
        self.assertEqual(result["status"], "invalid_request")
        self.assertEqual(result["schema_version"], SCHEMA_VERSION)

    @patch("mac_orchestrator.ui_probe.probe_chatgpt_ui", return_value={"status": "timeout"})
    @patch("builtins.print")
    def test_main_reports_ssh_without_leaking_other_app_names(self, printer, _probe):
        with patch.dict(os.environ, {"SSH_CONNECTION": "test"}, clear=True):
            self.assertEqual(main(), 2)
        output = printer.call_args.args[0]
        self.assertIn('"ssh_session": true', output)
        self.assertNotIn("iTerm2", output)
        self.assertTrue(printer.call_args.kwargs["flush"])


if __name__ == "__main__":
    unittest.main()
