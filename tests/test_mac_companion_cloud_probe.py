import base64
import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from mac_companion.cloud_probe import (
    REPO, ProbeError, read_approved_task, run_once, safe_result, recover_executed_result,
)
from mac_companion.protocol import TaskError


class CloudProbeTests(unittest.TestCase):
    def setUp(self):
        self.task_id = "A-DOCTOR-001"
        self.commit = "a" * 40
        self.parent = "b" * 40
        self.operation = "eda.doctor"
        self.private = True
        self.uploads = []
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name) / "state"

    def manifest(self):
        return json.dumps({
            "schema_version": "1", "task_id": self.task_id,
            "operation": self.operation, "parameters": {},
            "requested_by_commit": self.parent, "mode": "read_only",
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        }).encode()

    def setup_task(self):
        self.raw = self.manifest()
        self.digest = hashlib.sha256(self.raw).hexdigest()

    def github(self, method, endpoint, body=None):
        if endpoint == "user":
            return {"login": "jason-xhy"}
        if endpoint == f"repos/{REPO}":
            return {"private": self.private, "full_name": REPO}
        if endpoint == f"repos/{REPO}/contents/inbox/a/{self.task_id}.json?ref={self.commit}":
            return {"type": "file", "path": f"inbox/a/{self.task_id}.json",
                    "encoding": "base64", "size": len(self.raw),
                    "content": base64.b64encode(self.raw).decode()}
        if endpoint == f"repos/{REPO}/commits/{self.commit}":
            return {"sha": self.commit, "author": {"login": "jason-xhy"},
                    "committer": {"login": "jason-xhy"},
                    "parents": [{"sha": self.parent}]}
        if method == "PUT":
            self.uploads.append((endpoint, body))
            return {"commit": {"sha": "c" * 40}}
        if endpoint == f"repos/{REPO}/contents/outbox/a/{self.task_id}.json?ref=main":
            if not self.uploads:
                raise ProbeError("outbox result unavailable")
            return {"content": self.uploads[-1][1]["content"]}
        raise AssertionError(endpoint)

    def test_round_trip_only_publishes_allowlisted_fields(self):
        self.setup_task()
        run = Mock(return_value={"status": "success", "exit_code": 0,
                                 "stdout_redacted": '{"value":{"connected":true,"versionMatch":true,"resultChannel":false,"private":"SECRET"}}',
                                 "stderr_redacted": "SECRET", "stdout_sha256": "d" * 64})
        result = run_once(self.task_id, self.commit, self.digest, self.state, github_call=self.github, run=run)
        run.assert_called_once_with("eda.doctor", {})
        self.assertTrue(result["bridge_connected"])
        self.assertFalse(result["result_channel"])
        self.assertEqual(result["execution_status"], "success")
        self.assertEqual(len(self.uploads), 1)
        body = base64.b64decode(self.uploads[0][1]["content"])
        self.assertNotIn(b"SECRET", body)
        self.assertEqual(json.loads(body), result)
        self.assertEqual(json.loads((self.state / f"{self.task_id}.json").read_text()), result)
        with self.assertRaises(TaskError):
            run_once(self.task_id, self.commit, self.digest, self.state, github_call=self.github, run=run)
        self.assertEqual(run.call_count, 1)

    def test_wrong_hash_rejected_before_execution(self):
        self.setup_task()
        run = Mock()
        with self.assertRaisesRegex(ProbeError, "digest"):
            run_once(self.task_id, self.commit, "0" * 64, self.state, github_call=self.github, run=run)
        run.assert_not_called()
        self.assertEqual(self.uploads, [])

    def test_public_repository_rejected(self):
        self.setup_task()
        self.private = False
        with self.assertRaises(ProbeError):
            read_approved_task(self.task_id, self.commit, self.digest, self.github)

    def test_other_operation_rejected(self):
        self.operation = "shell.exec"
        self.setup_task()
        with self.assertRaisesRegex(ProbeError, "manifest rejected"):
            read_approved_task(self.task_id, self.commit, self.digest, self.github)

    def test_help_operation_output_is_bounded_and_redacted(self):
        output = "invoke help\n" + ("x" * 14000)
        result = safe_result(self.task_id, self.commit, "0" * 64,
                             {"status": "success", "exit_code": 0,
                              "stdout_redacted": output, "stderr_redacted": ""},
                             "eda.invoke_help")
        self.assertEqual(result["operation"], "eda.invoke_help")
        self.assertEqual(len(result["output_redacted"]), 12000)
        self.assertEqual(result["bridge_health"], "unknown")

    def test_help_operation_round_trip(self):
        self.operation = "eda.invoke_help"
        self.setup_task()
        run = Mock(return_value={"status": "success", "exit_code": 0,
                                 "stdout_redacted": "Usage: invoke --session <id> --code-file <file>",
                                 "stdout_sha256": "d" * 64})
        result = run_once(self.task_id, self.commit, self.digest, self.state,
                          github_call=self.github, run=run)
        run.assert_called_once_with("eda.invoke_help", {})
        self.assertEqual(result["operation"], "eda.invoke_help")
        self.assertIn("invoke --session", result["output_redacted"])

    def test_unknown_diagnostic_shape_not_reported_as_healthy(self):
        result = safe_result(self.task_id, self.commit, "0" * 64,
                             {"status":"success","exit_code":0,"stdout_redacted":'{"connected":"true"}'})
        self.assertIsNone(result["bridge_connected"])
        self.assertEqual(result["execution_status"], "success")

    def test_mismatched_parent_rejected(self):
        self.setup_task()
        self.parent = "c" * 40
        with self.assertRaisesRegex(ProbeError, "parent"):
            read_approved_task(self.task_id, self.commit, self.digest, self.github)

    def test_timeout_does_not_claim_bridge_health_and_filters_context(self):
        result = safe_result(self.task_id, self.commit, "0" * 64, {
            "status": "timeout", "exit_code": None,
            "stdout_redacted": '{"connected":true,"versionMatch":true,"resultChannel":true}',
            "elapsed_ms": 20004, "timeout_seconds": 20, "ssh_session": True,
            "environment": {"HOME": "private"},
        })
        self.assertEqual(result["bridge_health"], "unknown")
        self.assertIsNone(result["bridge_connected"])
        self.assertEqual(result["elapsed_ms"], 20004)
        self.assertEqual(result["timeout_seconds"], 20)
        self.assertTrue(result["ssh_session"])
        self.assertNotIn("environment", result)

    def test_reject_invalid_diagnostic_values_and_failed_eda_envelope(self):
        result = safe_result(self.task_id, self.commit, "0" * 64, {
            "status": "success", "exit_code": 0,
            "stdout_redacted": '{"ok":false,"value":{"connected":true,"versionMatch":true,"resultChannel":true}}',
            "elapsed_ms": "private", "timeout_seconds": True, "ssh_session": "private",
        })
        self.assertEqual(result["bridge_health"], "unknown")
        self.assertIsNone(result["elapsed_ms"])
        self.assertIsNone(result["timeout_seconds"])
        self.assertIsNone(result["ssh_session"])

    def test_failed_upload_resumes_from_saved_result_without_rerunning_cli(self):
        self.setup_task()
        run = Mock(return_value={"status": "success", "exit_code": 0,
                                 "stdout_redacted": "read-only help"})
        attempts = {"put": 0}

        def flaky_github(method, endpoint, body=None):
            if method == "PUT":
                attempts["put"] += 1
                if attempts["put"] == 1:
                    raise ProbeError("temporary upload failure")
            return self.github(method, endpoint, body)

        with self.assertRaisesRegex(ProbeError, "outbox result unavailable"):
            run_once(self.task_id, self.commit, self.digest, self.state,
                     github_call=flaky_github, run=run)
        with self.assertRaisesRegex(ProbeError, "outbox result unavailable"):
            run_once(self.task_id, self.commit, self.digest, self.state,
                     github_call=flaky_github, run=run)
        run.assert_called_once()
        self.assertEqual(attempts["put"], 1)

    def test_github_cli_environment_excludes_model_api_tokens(self):
        from mac_companion import cloud_probe
        with unittest.mock.patch("mac_companion.cloud_probe.shutil.which", return_value="/usr/local/bin/gh"), \
             unittest.mock.patch.dict("os.environ", {
                 "PATH": "/usr/local/bin", "HOME": "/Users/test",
                 "OPENAI_API_KEY": "must-not-inherit", "OTHER_SECRET": "must-not-inherit",
             }, clear=True), \
             unittest.mock.patch("mac_companion.cloud_probe.subprocess.run") as run:
            run.return_value = Mock(returncode=0, stdout='{"login":"jason-xhy"}', stderr="")
            cloud_probe.github("GET", "user")
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["cwd"], "/")
        self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
        self.assertNotIn("OTHER_SECRET", kwargs["env"])
        self.assertEqual(kwargs["env"]["GH_PROMPT_DISABLED"], "1")

    @patch("mac_companion.cloud_probe.shutil.which", return_value="/usr/local/bin/gh")
    @patch("mac_companion.cloud_probe.time.sleep")
    @patch("mac_companion.cloud_probe.subprocess.run")
    def test_github_get_retries_transient_http_503(self, run, sleep, _which):
        run.side_effect = [
            Mock(returncode=1, stdout="", stderr="gh: server error (HTTP 503)"),
            Mock(returncode=0, stdout='{"login":"jason-xhy"}', stderr=""),
        ]
        from mac_companion.cloud_probe import github
        result = github("GET", "user")
        self.assertEqual(result["login"], "jason-xhy")
        self.assertEqual(run.call_count, 2)
        sleep.assert_called_once_with(1)

    @patch("mac_companion.cloud_probe.shutil.which", return_value="/usr/local/bin/gh")
    @patch("mac_companion.cloud_probe.time.sleep")
    @patch("mac_companion.cloud_probe.subprocess.run")
    def test_github_get_does_not_retry_auth_failure(self, run, sleep, _which):
        run.return_value = Mock(returncode=1, stdout="", stderr="gh: HTTP 401")
        from mac_companion.cloud_probe import github
        with self.assertRaisesRegex(ProbeError, "request failed"):
            github("GET", "user")
        run.assert_called_once()
        sleep.assert_not_called()

    @patch("mac_companion.cloud_probe.shutil.which", return_value="/usr/local/bin/gh")
    @patch("mac_companion.cloud_probe.time.sleep")
    @patch("mac_companion.cloud_probe.subprocess.run")
    def test_github_put_is_not_retried_after_ambiguous_timeout(self, run, sleep, _which):
        from mac_companion.cloud_probe import github
        run.side_effect = __import__("subprocess").TimeoutExpired("gh", 30)
        with self.assertRaisesRegex(ProbeError, "outcome may require reconciliation"):
            github("PUT", "repos/example/result", {"content": "x"})
        run.assert_called_once()
        sleep.assert_not_called()

    def test_saved_result_recovers_without_refetching_expired_or_removed_manifest(self):
        self.setup_task()
        run = Mock(return_value={"status": "success", "exit_code": 0})
        def outage(method, endpoint, body=None):
            if method == "PUT":
                self.github(method, endpoint, body)
                raise ProbeError("acknowledgement lost")
            if "/outbox/" in endpoint:
                raise ProbeError("temporary outage")
            return self.github(method, endpoint, body)
        with self.assertRaisesRegex(ProbeError, "temporary outage"):
            run_once(self.task_id, self.commit, self.digest, self.state,
                     github_call=outage, run=run)
        def outbox_only(method, endpoint, body=None):
            if "/inbox/" in endpoint or "/commits/" in endpoint:
                raise AssertionError("must not fetch old manifest")
            return self.github(method, endpoint, body)
        recovered = run_once(self.task_id, self.commit, self.digest, self.state,
                             github_call=outbox_only, run=run)
        run.assert_called_once()
        self.assertEqual(recovered["task_commit"], self.commit)
        self.assertEqual(len(self.uploads), 1)

    def test_recovery_refuses_wrong_pin_and_corrupted_result(self):
        self.setup_task()
        run = Mock(return_value={"status": "success", "exit_code": 0})
        def outage(method, endpoint, body=None):
            if method == "PUT":
                raise ProbeError("temporary outage")
            return self.github(method, endpoint, body)
        with self.assertRaises(ProbeError):
            run_once(self.task_id, self.commit, self.digest, self.state,
                     github_call=outage, run=run)
        with self.assertRaisesRegex(ProbeError, "commit mismatch"):
            recover_executed_result(self.state, self.task_id, github_call=self.github,
                                    expected_commit="f" * 40)
        with self.assertRaisesRegex(ProbeError, "digest mismatch"):
            recover_executed_result(self.state, self.task_id, github_call=self.github,
                                    expected_digest="f" * 64)
        (self.state / f"{self.task_id}.json").write_text("{}")
        with self.assertRaisesRegex(ProbeError, "digest or size mismatch"):
            recover_executed_result(self.state, self.task_id, github_call=self.github)
        self.assertEqual(self.uploads, [])
        run.assert_called_once()

    def test_lost_acknowledgement_reconciles_byte_identical_result(self):
        self.setup_task()
        run = Mock(return_value={"status": "success", "exit_code": 0})
        saved = {}
        def lost_ack(method, endpoint, body=None):
            if method == "PUT":
                saved["content"] = body["content"]
                raise ProbeError("response lost")
            if "/outbox/" in endpoint:
                return saved
            return self.github(method, endpoint, body)
        result = run_once(self.task_id, self.commit, self.digest, self.state,
                          github_call=lost_ack, run=run)
        self.assertEqual(result["execution_status"], "success")
        run.assert_called_once()
        self.assertIsNone(recover_executed_result(self.state, self.task_id,
                                                  github_call=lost_ack))

    def test_legacy_executed_row_reconciles_without_resending_put(self):
        import sqlite3
        from contextlib import closing
        from mac_companion.runner import _atomic_json, _claim_task, _ledger_states, _mark_task_executed, _sha
        self.setup_task()
        ledger = self.state / "ledger.sqlite3"
        _claim_task(ledger, self.task_id, self.digest)
        path = self.state / f"{self.task_id}.json"
        payload = safe_result(self.task_id, self.commit, self.digest,
                              {"status": "success", "exit_code": 0}, self.operation)
        _atomic_json(path, payload)
        raw = path.read_bytes()
        _mark_task_executed(ledger, self.task_id, path, _sha(raw))
        with closing(sqlite3.connect(ledger)) as db, db:
            db.execute("UPDATE tasks SET status='executed' WHERE task_id=?", (self.task_id,))
        self.uploads.append(("preexisting", {"content": base64.b64encode(raw).decode()}))
        def readback_only(method, endpoint, body=None):
            if method == "PUT":
                raise AssertionError("legacy executed row must not send PUT without non-send proof")
            return self.github(method, endpoint, body)
        recovered = recover_executed_result(self.state, self.task_id, github_call=readback_only)
        self.assertEqual(recovered, payload)
        self.assertEqual(_ledger_states(ledger)[self.task_id], "published")
        self.assertEqual(len(self.uploads), 1)
