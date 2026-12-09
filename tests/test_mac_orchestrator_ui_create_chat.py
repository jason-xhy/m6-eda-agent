import os
import subprocess
import unittest
from unittest.mock import Mock, patch

from mac_orchestrator.ui_create_chat import _APPLESCRIPT, create_blank_chat, main


class ChatGPTCreateBlankChatTests(unittest.TestCase):
    def test_requires_explicit_confirmation(self):
        self.assertEqual(create_blank_chat()["status"], "confirmation_required")

    def test_requires_chat_mode_confirmation(self):
        self.assertEqual(create_blank_chat(confirmed=True)["status"], "chat_mode_confirmation_required")

    def test_refuses_ssh_session(self):
        with patch.dict(os.environ, {"SSH_CONNECTION": "local remote"}, clear=True):
            result = create_blank_chat(confirmed=True, chat_mode_confirmed=True)
        self.assertEqual(result["status"], "gui_session_required")
        self.assertFalse(result["model_request_sent"])

    def test_script_only_clicks_new_chat_menu_item(self):
        script = _APPLESCRIPT.lower()
        self.assertIn('name is "new chat"', script)
        self.assertIn("click newchatitem", script)
        for forbidden in ("keystroke", "clipboard", "key code", "submit", "type text"):
            self.assertNotIn(forbidden, script)

    @patch("mac_orchestrator.ui_create_chat.shutil.which", return_value="/usr/bin/osascript")
    @patch("mac_orchestrator.ui_create_chat.subprocess.run")
    def test_reports_blank_chat_without_model_or_api_usage(self, run, _which):
        run.return_value = Mock(
            returncode=0,
            stdout="status=menu_item_clicked\nchatgpt_frontmost=true\nwindow_count=1",
            stderr="",
        )
        result = create_blank_chat(confirmed=True, chat_mode_confirmed=True)
        self.assertEqual(result["status"], "menu_item_clicked")
        self.assertFalse(result["prompt_submitted"])
        self.assertFalse(result["model_request_sent"])
        self.assertFalse(result["api_call_made"])
        kwargs = run.call_args.kwargs
        self.assertFalse(kwargs["shell"])
        self.assertEqual(kwargs["cwd"], "/")

    @patch("mac_orchestrator.ui_create_chat.shutil.which", return_value="/usr/bin/osascript")
    @patch("mac_orchestrator.ui_create_chat.subprocess.run")
    def test_reports_accessibility_failure_without_claiming_success(self, run, _which):
        run.return_value = Mock(returncode=1, stdout="", stderr="not allowed assistive access")
        result = create_blank_chat(confirmed=True, chat_mode_confirmed=True)
        self.assertEqual(result["status"], "permission_or_ui_error")
        self.assertFalse(result["model_request_sent"])

    @patch("mac_orchestrator.ui_create_chat.create_blank_chat",
           return_value={"status": "menu_item_clicked", "model_request_sent": False})
    @patch("builtins.print")
    def test_cli_requires_flags_and_reports_json(self, printer, create):
        with patch("sys.argv", ["ui_create_chat", "--confirm", "--chat-mode-confirmed"]):
            self.assertEqual(main(), 0)
        create.assert_called_once_with(confirmed=True, chat_mode_confirmed=True)
        self.assertTrue(printer.call_args.kwargs["flush"])
