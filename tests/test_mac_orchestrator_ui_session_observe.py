import os
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from mac_orchestrator import ui_session_observe as observe


class ChatGPTSessionObservationTests(unittest.TestCase):
    def ok_output(self, *, frontmost="true", windows=1, elements=24,
                  text_areas=1, web_areas=1, url="https://chatgpt.com/c/123e4567-e89b-12d3-a456-426614174000"):
        return (
            "status=ok\n"
            f"chatgpt_frontmost={frontmost}\n"
            f"window_count={windows}\n"
            f"accessibility_element_count={elements}\n"
            f"text_area_count={text_areas}\n"
            f"web_area_count={web_areas}\n"
            f"web_area_url={url}"
        )

    def test_valid_chatgpt_axurl_yields_only_conversation_path_id(self):
        result = observe.parse_observation(self.ok_output())
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["session_ref"], "123e4567-e89b-12d3-a456-426614174000")
        self.assertTrue(result["session_ref_verified"])
        self.assertEqual(result["session_locator_state"], "verified_ax_url")
        self.assertEqual(result["composer_empty"], "unverified")
        self.assertEqual(result["chat_mode"], "unknown")

    def test_legacy_chat_host_is_allowed_and_query_is_discarded(self):
        result = observe.parse_observation(self.ok_output(
            url="https://chat.openai.com/c/123e4567-e89b-12d3-a456-426614174000?token=do-not-return#fragment"
        ))
        self.assertTrue(result["session_ref_verified"])
        self.assertNotIn("token", repr(result))
        self.assertNotIn("fragment", repr(result))

    def test_blank_chat_root_has_no_assigned_session_locator(self):
        result = observe.parse_observation(self.ok_output(url="https://chatgpt.com/"))
        self.assertEqual(result["session_locator_state"], "not_assigned")
        self.assertIsNone(result["session_ref"])
        self.assertFalse(result["session_ref_verified"])

    def test_untrusted_hosts_schemes_and_userinfo_are_rejected(self):
        for url in (
            "https://chatgpt.com.evil.example/c/123e4567-e89b-12d3-a456-426614174000",
            "http://chatgpt.com/c/123e4567-e89b-12d3-a456-426614174000",
            "https://user@chatgpt.com/c/123e4567-e89b-12d3-a456-426614174000",
            "https://chatgpt.com:443/c/123e4567-e89b-12d3-a456-426614174000",
        ):
            with self.subTest(url=url):
                result = observe.parse_observation(self.ok_output(url=url))
                self.assertEqual(result["session_locator_state"], "untrusted_url")
                self.assertFalse(result["session_ref_verified"])
                self.assertNotIn(url, repr(result))

    def test_unsupported_path_and_malformed_id_are_not_session_refs(self):
        for url in (
            "https://chatgpt.com/share/123e4567-e89b-12d3-a456-426614174000",
            "https://chatgpt.com/c/not-a-uuid",
        ):
            result = observe.parse_observation(self.ok_output(url=url))
            self.assertEqual(result["session_locator_state"], "unsupported_path")
            self.assertFalse(result["session_ref_verified"])

    def test_single_text_area_is_only_a_candidate_not_a_verified_composer(self):
        result = observe.parse_observation(self.ok_output(text_areas=1))
        self.assertEqual(result["text_entry_candidate_state"], "single_text_area_candidate")
        self.assertEqual(result["composer_empty"], "unverified")
        self.assertFalse(result["ui_action_performed"])

    def test_multiple_text_areas_are_ambiguous(self):
        result = observe.parse_observation(self.ok_output(text_areas=3))
        self.assertEqual(result["text_entry_candidate_state"], "multiple_text_area_candidates")

    def test_no_text_area_does_not_claim_composer_presence(self):
        result = observe.parse_observation(self.ok_output(text_areas=0))
        self.assertEqual(result["text_entry_candidate_state"], "no_text_area")
        self.assertEqual(result["composer_empty"], "unverified")

    def test_non_frontmost_chatgpt_is_observed_without_activation(self):
        result = observe.parse_observation(self.ok_output(frontmost="false"))
        self.assertFalse(result["chatgpt_frontmost"])
        self.assertFalse(result["ui_action_performed"])

    def test_process_and_window_failures_fail_closed(self):
        for status in ("not_running", "ambiguous_process", "no_window", "ambiguous_window",
                       "tree_too_large", "accessibility_error", "no_web_area",
                       "ambiguous_web_area", "url_unavailable", "ambiguous_url"):
            with self.subTest(status=status):
                result = observe.parse_observation("status=" + status)
                self.assertEqual(result["status"], status)
                self.assertFalse(result["session_ref_verified"])

    def test_unknown_session_locator_and_content_fields_are_discarded(self):
        result = observe.parse_observation(
            self.ok_output() + "\nconversation_id=secret\ncomposer_text=private prompt\nwindow_title=private"
        )
        self.assertEqual(result["status"], "invalid_output")
        self.assertNotIn("secret", repr(result))
        self.assertNotIn("private", repr(result))

    def test_duplicate_or_malformed_fields_are_rejected(self):
        for output in (
            self.ok_output() + "\ntext_area_count=1",
            self.ok_output() + "\nprivate=secret",
            self.ok_output().replace("chatgpt_frontmost=true", "chatgpt_frontmost=yes"),
            self.ok_output().replace("text_area_count=1", "text_area_count=-1"),
            self.ok_output().replace("window_count=1", "window_count=65"),
            self.ok_output().replace("accessibility_element_count=24", "accessibility_element_count=513"),
            self.ok_output().replace("web_area_count=1", "web_area_count=2"),
        ):
            with self.subTest(output=output):
                self.assertEqual(observe.parse_observation(output)["status"], "invalid_output")

    def test_output_limits_are_enforced(self):
        self.assertEqual(observe.parse_observation("x" * 2100)["error_code"], "OUTPUT_LIMIT")
        self.assertEqual(observe.parse_observation("status=ok\n" + "x" * 1700)["error_code"], "OUTPUT_LIMIT")

    def test_applescript_reads_only_axrole_and_axurl_without_ui_actions(self):
        script = observe._APPLESCRIPT.lower()
        for forbidden in (
            "click ", "keystroke", "key code", "activate", "set frontmost of",
            "axvalue", "window title", "clipboard", "message history",
        ):
            self.assertNotIn(forbidden, script)
        self.assertIn('value of attribute "axrole"', script)
        self.assertIn('value of attribute "axurl"', script)
        self.assertIn('if rolename is "axwebarea"', script)
        self.assertIn("entire contents of window 1", script)

    @patch.object(observe, "_local_gui_session", return_value=False)
    @patch.object(observe.subprocess, "run")
    def test_refuses_ssh_or_non_gui_without_invoking_osascript(self, run, _local):
        result = observe.observe_chatgpt_session()
        self.assertEqual(result["status"], "gui_session_required")
        run.assert_not_called()

    def test_local_gui_requires_console_owner(self):
        with patch.object(observe.sys, "platform", "linux"), patch.object(observe.os, "stat") as stat:
            self.assertFalse(observe._local_gui_session())
            stat.assert_not_called()
        with patch.object(observe.sys, "platform", "darwin"), patch.dict(os.environ, {}, clear=True), \
                patch.object(observe.os, "getuid", return_value=501), \
                patch.object(observe.os, "stat", return_value=SimpleNamespace(st_uid=501)):
            self.assertTrue(observe._local_gui_session())
        with patch.object(observe.sys, "platform", "darwin"), patch.dict(os.environ, {"SSH_TTY": "fixture"}, clear=True), \
                patch.object(observe.os, "getuid", return_value=501):
            self.assertFalse(observe._local_gui_session())

    def test_invalid_timeout_and_missing_osascript_fail_closed(self):
        with patch.object(observe, "_local_gui_session", return_value=True):
            self.assertEqual(observe.observe_chatgpt_session(timeout=0)["status"], "invalid_request")
            with patch.object(observe._OSASCRIPT.__class__, "is_file", return_value=False):
                self.assertEqual(observe.observe_chatgpt_session()["status"], "unavailable")

    def call_probe(self, completed=None, exception=None):
        with patch.object(observe, "_local_gui_session", return_value=True), \
                patch.object(observe._OSASCRIPT.__class__, "is_file", return_value=True), \
                patch.object(observe.os, "access", return_value=True), \
                patch.object(observe.subprocess, "run", return_value=completed, side_effect=exception) as run:
            result = observe.observe_chatgpt_session()
            run.assert_called_once()
            args, kwargs = run.call_args
            self.assertEqual(args[0][:2], ["/usr/bin/osascript", "-e"])
            self.assertFalse(kwargs["shell"])
            self.assertEqual(kwargs["cwd"], "/")
            self.assertNotIn("PATH", kwargs["env"])
            return result

    def test_fixed_command_and_successful_metadata_parse(self):
        completed = Mock(returncode=0, stdout=self.ok_output(), stderr="")
        result = self.call_probe(completed=completed)
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["session_ref_verified"])
        self.assertFalse(result["ui_action_performed"])

    def test_timeout_launch_failure_and_nonzero_exit_do_not_leak_details(self):
        cases = (
            (None, subprocess.TimeoutExpired("osascript", 8), "AX_TIMEOUT"),
            (None, OSError("private path"), "OSASCRIPT_LAUNCH_FAILED"),
            (Mock(returncode=1, stdout="", stderr="private account data"), None, "AX_INSPECTION_FAILED"),
        )
        for completed, exception, code in cases:
            with self.subTest(code=code):
                result = self.call_probe(completed=completed, exception=exception)
                self.assertEqual(result["error_code"], code)
                self.assertNotIn("private", repr(result))

    @patch.object(observe, "observe_chatgpt_session")
    @patch("builtins.print")
    def test_cli_redacts_raw_session_locator(self, printer, observer):
        session_ref = "123e4567-e89b-12d3-a456-426614174000"
        observer.return_value = {
            "schema_version": "2", "status": "ok", "session_ref": session_ref,
            "session_ref_verified": True, "prompt_submitted": False,
            "api_call_made": False, "ui_action_performed": False,
        }
        with patch("sys.argv", ["ui_session_observe"]):
            self.assertEqual(observe.main(), 0)
        printed = printer.call_args.args[0]
        self.assertNotIn(session_ref, printed)
        self.assertIn('"session_ref_present": true', printed)


if __name__ == "__main__":
    unittest.main()
