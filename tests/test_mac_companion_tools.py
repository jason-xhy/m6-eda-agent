import hashlib
import os
import subprocess
import unittest
from unittest.mock import Mock, patch

from mac_companion.protocol import TaskError
from mac_companion.tools import (
    companion_health, companion_eda_doc_api, run_readonly_operation,
    companion_eda_invoke_help, companion_eda_functions_help,
)


class CompanionToolTests(unittest.TestCase):
    def test_health_checks_version_and_bridge_only(self):
        with patch("mac_companion.tools.run_readonly_operation", side_effect=[
            {"status": "success", "stdout_redacted": "4.1.78"},
            {"status": "success", "exit_code": 0,
             "stdout_redacted": '{"connected":true,"versionMatch":true,"resultChannel":true}'},
        ]) as run:
            result = companion_health()
        self.assertEqual(result["status"], "healthy")
        self.assertFalse(result["project_accessed"])
        self.assertEqual(run.call_args_list[0].args[0], "eda.version")
        self.assertEqual(run.call_args_list[1].args[0], "eda.doctor")

    def test_health_degraded_when_bridge_fails(self):
        with patch("mac_companion.tools.run_readonly_operation", side_effect=[
            {"status": "success"}, {"status": "command_failed"},
        ]):
            result = companion_health()
        self.assertEqual(result["status"], "degraded")

    def test_doc_api_uses_fixed_allowlisted_operation(self):
        with patch("mac_companion.tools.run_readonly_operation", return_value={"status": "success"}) as run:
            result = companion_eda_doc_api("SCH_PrimitiveComponent", "getAll")
        self.assertEqual(result["status"], "success")
        run.assert_called_once_with("eda.doc_api", {
            "class_name": "SCH_PrimitiveComponent", "method_name": "getAll"
        })

    def test_doc_api_rejects_command_injection(self):
        with self.assertRaises(TaskError):
            companion_eda_doc_api("SCH_PrimitiveComponent;touch")

    def test_rejects_invalid_timeout(self):
        with self.assertRaises(ValueError):
            run_readonly_operation("eda.version", timeout=999)

    @patch("mac_companion.tools.subprocess.run")
    @patch("mac_companion.tools.Path.is_file", return_value=True)
    def test_subprocess_uses_no_shell_and_minimal_environment(self, _is_file, run):
        run.return_value = Mock(returncode=0, stdout="4.1.78", stderr="")
        with patch("mac_companion.tools.Path.is_absolute", return_value=True):
            result = run_readonly_operation("eda.version")
        self.assertEqual(result["status"], "success")
        kwargs = run.call_args.kwargs
        self.assertFalse(kwargs["shell"])
        self.assertEqual(kwargs["cwd"], "/")
        self.assertNotIn("OPENAI_API_KEY", kwargs["env"])

    def test_health_does_not_infer_bridge_from_exit_zero(self):
        with patch("mac_companion.tools.run_readonly_operation", side_effect=[
            {"status": "success"},
            {"status": "success", "exit_code": 0, "stdout_redacted": '{"connected":false}'},
        ]):
            self.assertEqual(companion_health()["status"], "degraded")

    def test_health_unknown_without_doctor_fields(self):
        with patch("mac_companion.tools.run_readonly_operation", side_effect=[
            {"status": "success"},
            {"status": "success", "exit_code": 0, "stdout_redacted": "{}"},
        ]):
            self.assertEqual(companion_health()["status"], "unknown")

    @patch("mac_companion.tools.subprocess.run")
    @patch("mac_companion.tools.Path.is_file", return_value=True)
    def test_timeout_records_partial_hashes_not_raw_output(self, _is_file, run):
        run.side_effect = subprocess.TimeoutExpired("doctor", 20, output=b"private", stderr=b"secret")
        with patch.dict(os.environ, {"SSH_CONNECTION": "private address"}, clear=True):
            result = run_readonly_operation("eda.doctor")
        self.assertEqual(result["status"], "timeout")
        self.assertEqual(result["timeout_seconds"], 20)
        self.assertTrue(result["ssh_session"])
        self.assertGreaterEqual(result["elapsed_ms"], 0)
        self.assertEqual(result["stdout_sha256"], hashlib.sha256(b"private").hexdigest())
        self.assertEqual(result["stderr_sha256"], hashlib.sha256(b"secret").hexdigest())
        self.assertNotIn("stdout_redacted", result)
        self.assertNotIn("stderr_redacted", result)

    @patch("mac_companion.tools.subprocess.run", side_effect=PermissionError("private path"))
    @patch("mac_companion.tools.Path.is_file", return_value=True)
    def test_launch_error_returns_generic_diagnostic(self, _is_file, _run):
        result = run_readonly_operation("eda.doctor")
        self.assertEqual(result["status"], "local_error")
        self.assertNotIn("private path", str(result))

    def test_invoke_help_is_fixed_read_only_operation(self):
        with patch("mac_companion.tools.run_readonly_operation", return_value={"status": "success"}) as run:
            companion_eda_invoke_help()
        run.assert_called_once_with("eda.invoke_help")

    def test_functions_help_is_fixed_read_only_operation(self):
        with patch("mac_companion.tools.run_readonly_operation", return_value={"status": "success"}) as run:
            companion_eda_functions_help()
        run.assert_called_once_with("eda.functions_help")
