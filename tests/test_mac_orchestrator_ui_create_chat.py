import os
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from mac_orchestrator import ui_create_chat as ui


class ChatGPTCreateBlankChatTests(unittest.TestCase):
    def test_requires_explicit_confirmation(self):
        for value in (False, 1, "yes", None):
            with self.subTest(value=value), patch.object(ui, "_local_gui") as gui:
                self.assertEqual(ui.create_blank_chat(confirmed=value)["status"], "confirmation_required")
                gui.assert_not_called()

    def test_requires_chat_mode_confirmation(self):
        self.assertEqual(ui.create_blank_chat(confirmed=True)["status"], "chat_mode_confirmation_required")

    def test_refuses_ssh_session(self):
        with patch.object(ui.sys, "platform", "darwin"), patch.object(ui.os, "getuid", return_value=501), \
                patch.dict(os.environ, {"SSH_CONNECTION": "local remote"}, clear=True):
            result = ui.create_blank_chat(confirmed=True, chat_mode_confirmed=True)
        self.assertEqual(result["status"], "gui_session_required")
        self.assertFalse(result["model_request_sent"])

    def test_local_gui_requires_console_owner_and_nonroot_macos(self):
        with patch.object(ui.sys, "platform", "linux"), patch.object(ui.os, "stat") as stat:
            self.assertFalse(ui._local_gui())
            stat.assert_not_called()
        with patch.object(ui.sys, "platform", "darwin"), patch.dict(os.environ, {}, clear=True), \
                patch.object(ui.os, "getuid", return_value=501), \
                patch.object(ui.os, "stat", return_value=SimpleNamespace(st_uid=502)) as stat:
            self.assertFalse(ui._local_gui())
            stat.return_value = SimpleNamespace(st_uid=501)
            self.assertTrue(ui._local_gui())
            stat.side_effect = OSError("private")
            self.assertFalse(ui._local_gui())

    def test_script_only_clicks_new_chat_menu_item(self):
        script = ui._APPLESCRIPT.lower()
        self.assertIn('name is "new chat"', script)
        self.assertEqual(script.count("click newchatitem"), 1)
        for forbidden in ("keystroke", "clipboard", "key code", "submit", "type text"):
            self.assertNotIn(forbidden, script)

    def call(self, completed=None, exception=None):
        with patch.object(ui, "_local_gui", return_value=True), \
                patch.object(ui.Path, "is_file", return_value=True), \
                patch.object(ui.os, "access", return_value=True), \
                patch.object(ui.subprocess, "run", return_value=completed, side_effect=exception) as run:
            result = ui.create_blank_chat(confirmed=True, chat_mode_confirmed=True)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][0], "/usr/bin/osascript")
            self.assertFalse(run.call_args.kwargs["shell"])
            self.assertEqual(run.call_args.kwargs["cwd"], "/")
            self.assertNotIn("PATH", run.call_args.kwargs["env"])
        return result

    def test_reports_blank_chat_request_without_model_or_session_receipt(self):
        result = self.call(Mock(returncode=0, stdout="status=menu_item_clicked\nchatgpt_frontmost=true\nwindow_count=1", stderr=""))
        self.assertEqual(result["status"], "menu_item_clicked")
        self.assertEqual(result["blank_chat_effect"], "requested")
        for field in ("prompt_submitted", "model_request_sent", "api_call_made", "session_ref_verified", "automatic_replay"):
            self.assertFalse(result[field])

    def test_nonzero_exit_redacts_error_and_quarantines_uncertainty(self):
        result = self.call(Mock(returncode=1, stdout="", stderr="private-account"))
        self.assertEqual(result["status"], "permission_or_ui_error")
        self.assertEqual(result["blank_chat_effect"], "unknown")
        self.assertNotIn("private", str(result))

    def test_timeout_and_launch_failure_never_retry(self):
        for exc in (subprocess.TimeoutExpired("osascript", 8), OSError("private"), UnicodeError("private")):
            with self.subTest(exc=type(exc).__name__):
                result = self.call(exception=exc)
                self.assertEqual(result["blank_chat_effect"], "unknown")
                self.assertFalse(result["automatic_replay"])

    @patch.object(ui, "create_blank_chat", return_value={"status": "menu_item_clicked", "model_request_sent": False})
    @patch("builtins.print")
    def test_cli_requires_flags_and_reports_json(self, printer, create):
        with patch("sys.argv", ["ui_create_chat", "--confirm", "--chat-mode-confirmed"]):
            self.assertEqual(ui.main(), 0)
        create.assert_called_once_with(confirmed=True, chat_mode_confirmed=True)
        self.assertTrue(printer.call_args.kwargs["flush"])
