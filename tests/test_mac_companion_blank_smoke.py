"""F004 white-box tests for the Mac UI smoke result contract."""
import unittest
from unittest.mock import patch
from mac_orchestrator import ui_create_chat as ui


class BlankSmokeContractTests(unittest.TestCase):
    def test_strict_response_allowlist(self):
        for stdout in ("", "status=private", "status=menu_item_clicked", "x" * 513,
                       "status=chatgpt_process_not_unique\nstatus=menu_item_clicked",
                       "status=menu_item_clicked\nchatgpt_frontmost=true\nwindow_count=-1",
                       "status=menu_item_clicked\nchatgpt_frontmost=maybe\nwindow_count=1",
                       "status=menu_item_clicked\nchatgpt_frontmost=true\nwindow_count=100",
                       "status=menu_item_clicked\nchatgpt_frontmost=true\nwindow_count=1\nprivate=secret"):
            with self.subTest(stdout=stdout):
                result = ui._parse_result(stdout)
                self.assertEqual(result["status"], "invalid_output")
                self.assertEqual(result["blank_chat_effect"], "unknown")
                self.assertNotIn("secret", repr(result))
                self.assertFalse(result["session_ref_verified"])

    def test_foreground_or_window_postcondition_failure_is_unknown(self):
        for frontmost, windows in (("false", 1), ("true", 0), ("true", 2)):
            result = ui._parse_result(f"status=menu_item_clicked\nchatgpt_frontmost={frontmost}\nwindow_count={windows}")
            self.assertEqual(result["status"], "postcondition_unverified")
            self.assertEqual(result["blank_chat_effect"], "unknown")

    def test_only_known_preclick_failures_are_definite(self):
        for status in ui._NO_CLICK:
            result = ui._parse_result("status=" + status)
            self.assertEqual(result["status"], status)
            self.assertEqual(result["blank_chat_effect"], "not_started")
            self.assertFalse(result["automatic_replay"])

    def test_no_process_invocation_when_local_prerequisite_missing(self):
        with patch.object(ui, "_local_gui", return_value=True), patch.object(ui.Path, "is_file", return_value=False), \
                patch.object(ui.subprocess, "run") as run:
            self.assertEqual(ui.create_blank_chat(confirmed=True, chat_mode_confirmed=True)["status"], "unavailable")
            run.assert_not_called()
        with patch.object(ui, "_local_gui", return_value=True), patch.object(ui.subprocess, "run") as run:
            self.assertEqual(ui.create_blank_chat(confirmed=True, chat_mode_confirmed=True, timeout=True)["status"], "invalid_timeout")
            run.assert_not_called()
