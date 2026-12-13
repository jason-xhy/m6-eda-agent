import json
import os
import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mac_companion import ssh_runtime as r
from mac_companion.local_runtime import RuntimeBlocked


class SSHRuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "state"
        self.checkout = Path(tmp.name) / "checkout"
        (self.checkout / "mac_companion").mkdir(parents=True)
        (self.checkout / "mac_companion/local_runtime.py").touch()
        self.python = Path(tmp.name) / "python"
        self.python.touch()
        self.python.chmod(0o700)
        self.service = f"gui/{os.getuid()}/{r.LABEL}"

    def test_plist_fixed_scope_private_and_no_persistence(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "fixture-secret",
                                     "SSH_CONNECTION": "fixture-connection"}):
            plist, stdout, stderr = r._prepare_job(self.root, self.checkout, self.python)
        data = plistlib.loads(plist.read_bytes())
        self.assertEqual(data["ProgramArguments"], [
            str(self.python), "-u", "-m", "mac_companion.local_runtime",
            "--confirm-readonly", "--prepare-local", "--require-aqua"])
        self.assertEqual(data["WorkingDirectory"], str(self.checkout))
        self.assertEqual(data["LimitLoadToSessionType"], "Aqua")
        self.assertFalse(data["KeepAlive"])
        self.assertTrue(data["RunAtLoad"])
        self.assertNotIn("LaunchAgents", str(plist))
        self.assertNotIn("fixture-secret", str(data))
        self.assertNotIn("SSH_CONNECTION", data["EnvironmentVariables"])
        for file in (plist, stdout, stderr):
            self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(plist.parent.stat().st_mode & 0o777, 0o700)

    def test_invalid_checkout_and_python_do_not_prepare(self):
        for checkout, python in ((Path("relative"), self.python),
                                 (self.checkout, Path("/missing-python"))):
            with self.assertRaises(RuntimeBlocked):
                r._prepare_job(self.root, checkout, python)
        self.assertFalse(self.root.exists())

    def test_requires_same_user_logged_in_gui_domain_not_root(self):
        with patch.object(r.sys, "platform", "linux"):
            with self.assertRaisesRegex(RuntimeBlocked, "MACOS"):
                r._domain()
        with patch.object(r.sys, "platform", "darwin"), patch.object(r.os, "getuid", return_value=0):
            with self.assertRaisesRegex(RuntimeBlocked, "NON_ROOT"):
                r._domain()
        with patch.object(r.sys, "platform", "darwin"), patch.object(r.os, "getuid", return_value=501), \
             patch.object(r.runtime, "_console_session", return_value=False) as console, \
             patch.object(r, "_launchctl") as launch:
            with self.assertRaisesRegex(RuntimeBlocked, "GUI_LOGIN"):
                r._domain()
            launch.assert_not_called()
            console.return_value = True
            launch.return_value = Mock(returncode=1)
            with self.assertRaisesRegex(RuntimeBlocked, "GUI_DOMAIN"):
                r._domain()
            launch.return_value = Mock(returncode=0)
            self.assertEqual(r._domain(), "gui/501")
            launch.assert_called_with("print", "gui/501")

    def test_start_is_one_fixed_bootstrap_and_observes_actual_child(self):
        with patch.object(r, "_domain", return_value=f"gui/{os.getuid()}"), \
             patch.object(r, "_launchctl", side_effect=[Mock(returncode=1), Mock(returncode=0)]) as ctl, \
             patch.object(r.runtime, "existing_workers", return_value=[]), \
             patch.object(r, "_wait_for_observation", return_value={"status": "worker_observed"}):
            result = r.start(self.root, self.checkout, self.python, wait_seconds=1)
        self.assertEqual(result["status"], "worker_observed")
        self.assertFalse(result["persistent_install"])
        self.assertEqual(ctl.call_count, 2)
        self.assertEqual(ctl.call_args.args[:2], ("bootstrap", f"gui/{os.getuid()}"))

    def test_duplicate_job_or_legacy_conflict_blocks_without_writes(self):
        with patch.object(r, "_domain", return_value=f"gui/{os.getuid()}"), \
             patch.object(r, "_launchctl", return_value=Mock(returncode=0)) as ctl, \
             patch.object(r.runtime, "existing_workers", return_value=[]) as workers:
            with self.assertRaisesRegex(RuntimeBlocked, "ALREADY_REGISTERED"):
                r.start(self.root, self.checkout, self.python)
            workers.assert_not_called()
            ctl.return_value = Mock(returncode=1)
            workers.return_value = [{"pid": 123, "module": "mac_companion.daemon"}]
            with self.assertRaisesRegex(RuntimeBlocked, "EXISTING_WORKERS") as failure:
                r.start(self.root, self.checkout, self.python)
            self.assertEqual(failure.exception.conflicts[0]["pid"], 123)
        self.assertFalse(self.root.exists())

    def test_failed_bootstrap_checks_registration_never_replays(self):
        for recovered in (False, True):
            with patch.object(r, "_domain", return_value=f"gui/{os.getuid()}"), \
                 patch.object(r, "_launchctl", side_effect=[
                     Mock(returncode=1), Mock(returncode=1), Mock(returncode=0 if recovered else 1)]) as ctl, \
                 patch.object(r.runtime, "existing_workers", return_value=[]), \
                 patch.object(r, "_wait_for_observation", return_value={"status": "launch_requested"}):
                if recovered:
                    self.assertEqual(r.start(self.root, self.checkout, self.python)["status"],
                                     "launch_requested")
                else:
                    with self.assertRaisesRegex(RuntimeBlocked, "BOOTSTRAP_FAILED"):
                        r.start(self.root, self.checkout, self.python)
                self.assertEqual(sum(c.args[0] == "bootstrap" for c in ctl.call_args_list), 1)

    def test_readiness_distinguishes_request_start_and_observed_worker(self):
        _, log, _ = r._prepare_job(self.root, self.checkout, self.python)
        self.assertIsNone(r._observation(log))
        log.write_text('not JSON\n{"status":"starting","checks":{"environment":"ok"}}\n')
        self.assertEqual(r._observation(log)["status"], "preflight_passed")
        with log.open("a") as f:
            f.write(json.dumps({"schema_version": "1", "workers": {"daemon-a": {
                "phase": "polling", "freshness": "recent"}}}) + "\n")
        self.assertEqual(r._observation(log)["status"], "worker_observed")
        log.write_text('{"status":"blocked","reason":"AQUA_SESSION_REQUIRED"}\n')
        self.assertEqual(r._observation(log)["reason"], "AQUA_SESSION_REQUIRED")

    def test_observation_timeout_never_claims_running(self):
        with patch.object(r, "_observation", return_value=None), \
             patch.object(r.time, "monotonic", side_effect=[0, 1]):
            self.assertEqual(r._wait_for_observation(self.root / "missing", 1),
                             {"status": "launch_requested"})
        with patch.object(r, "_observation", side_effect=[None, {"status": "worker_observed"}]), \
             patch.object(r.time, "monotonic", side_effect=[0, 0]), patch.object(r.time, "sleep"):
            self.assertEqual(r._wait_for_observation(self.root / "missing", 1)["status"],
                             "worker_observed")

    def test_status_never_claims_liveness_and_cli_reports_errors(self):
        with patch.object(r, "_domain", return_value=f"gui/{os.getuid()}"), \
             patch.object(r, "_launchctl", return_value=Mock(returncode=0)) as ctl:
            self.assertEqual(r.registered_status()["status"], "registered")
            self.assertFalse(r.registered_status()["running_verified"])
            ctl.return_value = Mock(returncode=1)
            self.assertEqual(r.registered_status()["status"], "unobserved")
        with patch("sys.argv", ["ssh_runtime", "--confirm-readonly", "--wait-seconds", "0"]), \
             patch("builtins.print") as printer:
            self.assertEqual(r.main(), 2)
            self.assertEqual(json.loads(printer.call_args.args[0])["reason"], "INVALID_WAIT")
        with patch("sys.argv", ["ssh_runtime", "--status"]), \
             patch.object(r, "registered_status", return_value={"status": "registered"}), \
             patch("builtins.print"):
            self.assertEqual(r.main(), 0)

    def test_launchctl_fixed_command_and_timeout(self):
        with patch.object(r.subprocess, "run", return_value=Mock(returncode=0)) as run:
            r._launchctl("print", "gui/501")
            self.assertEqual(run.call_args.args[0], ["/bin/launchctl", "print", "gui/501"])
            self.assertEqual(run.call_args.kwargs["timeout"], 15)
            run.side_effect = subprocess.TimeoutExpired("launchctl", 15)
            with self.assertRaisesRegex(RuntimeBlocked, "LAUNCHCTL"):
                r._launchctl("print", "gui/501")


    def _prior_blocked(self):
        plist, stdout, _ = r._prepare_job(self.root, self.checkout, self.python)
        stdout.write_text(json.dumps({"status": "blocked", "reason": "EDA_BRIDGE_NOT_HEALTHY",
                                      "checks": {"environment": "ok", "existing_workers": "ok"}}) + "\n")
        registration = (f"{self.service} = {{\n\tactive count = 0\n\tpath = {plist}\n"
                        "\tstate = not running\n\tlast exit code = 2\n}\n")
        return plist, stdout, registration

    def test_recovery_only_replaces_verified_inactive_blocked_pilot(self):
        plist, _, registration = self._prior_blocked()
        self.assertEqual(r._stopped_pilot_path(self.root, registration), plist)
        with patch.object(r.runtime, "existing_workers", return_value=[]), \
             patch.object(r, "_launchctl", side_effect=[
                 Mock(returncode=0, stdout=registration), Mock(returncode=0),
                 Mock(returncode=1)]) as ctl:
            r._recover_blocked(self.root, self.service, registration)
        self.assertEqual([c.args for c in ctl.call_args_list],
                         [("print", self.service), ("bootout", self.service), ("print", self.service)])
        self.assertTrue(plist.exists())

    def test_recovery_rejects_active_or_unknown_job_and_started_logs(self):
        plist, stdout, registration = self._prior_blocked()
        for modified in (registration.replace("not running", "running"),
                         registration.replace("active count = 0", "active count = 1"),
                         registration.replace("last exit code = 2", "last exit code = 0"),
                         registration.replace(str(plist), "/tmp/other.plist"),
                         registration.replace("state = not running", "state = not running\n\tpid = 123")):
            with self.subTest(modified=modified), self.assertRaisesRegex(RuntimeBlocked, "RECOVERY_NOT_VERIFIED"):
                r._stopped_pilot_path(self.root, modified)
        with stdout.open("a") as handle:
            handle.write('{"status":"starting"}\n')
        with self.assertRaisesRegex(RuntimeBlocked, "RECOVERY_NOT_VERIFIED"):
            r._stopped_pilot_path(self.root, registration)

    def test_recovery_refuses_state_change_or_worker_conflict(self):
        _, _, registration = self._prior_blocked()
        with patch.object(r.runtime, "existing_workers", return_value=[]), \
             patch.object(r, "_launchctl", return_value=Mock(returncode=0,
                 stdout=registration.replace("not running", "running"))) as ctl:
            with self.assertRaisesRegex(RuntimeBlocked, "RECOVERY_NOT_VERIFIED"):
                r._recover_blocked(self.root, self.service, registration)
            ctl.assert_called_once_with("print", self.service)
        with patch.object(r.runtime, "existing_workers",
                          return_value=[{"pid": 7, "module": "mac_companion.daemon"}]), \
             patch.object(r, "_launchctl") as ctl:
            with self.assertRaisesRegex(RuntimeBlocked, "EXISTING_WORKERS"):
                r._recover_blocked(self.root, self.service, registration)
            ctl.assert_not_called()

    def test_degraded_option_is_explicit_and_forwarded_in_fixed_args(self):
        plist, _, _ = r._prepare_job(self.root, self.checkout, self.python,
                                      allow_bridge_degraded=True)
        self.assertEqual(plistlib.loads(plist.read_bytes())["ProgramArguments"][-1],
                         "--allow-bridge-degraded")

    def test_start_with_recovery_uses_verified_prior_job_only(self):
        _, _, registration = self._prior_blocked()
        with patch.object(r, "_domain", return_value=f"gui/{os.getuid()}"), \
             patch.object(r, "_launchctl", side_effect=[Mock(returncode=0, stdout=registration),
                                                        Mock(returncode=0)]), \
             patch.object(r, "_recover_blocked") as recover, \
             patch.object(r.runtime, "existing_workers", return_value=[]), \
             patch.object(r, "_wait_for_observation", return_value={"status": "worker_observed"}):
            outcome = r.start(self.root, self.checkout, self.python, recover_blocked=True,
                              allow_bridge_degraded=True)
        recover.assert_called_once_with(self.root, self.service, registration)
        self.assertEqual(outcome["status"], "worker_observed")


    def test_transient_watchdog_failure_does_not_report_terminal_startup(self):
        _, log, _ = r._prepare_job(self.root, self.checkout, self.python)
        start = {"status": "starting", "checks": {"eda_bridge": "degraded_readonly_discovery"}}
        blocked = {"status": "blocked", "error_type": "OperationalError"}
        healthy = {"schema_version": "1", "workers": {
            "daemon-a": {"phase": "polling", "freshness": "recent"}}}
        log.write_text("\n".join(map(json.dumps, (start, blocked))) + "\n")
        observed = r._observation(log)
        self.assertEqual(observed["status"], "preflight_passed")
        self.assertEqual(observed["checks"], start["checks"])
        self.assertEqual(observed["last_watchdog_error"], "OperationalError")
        with log.open("a") as f:
            f.write(json.dumps(healthy) + "\n")
        observed = r._observation(log)
        self.assertEqual(observed["status"], "worker_observed")
        self.assertEqual(observed["watchdog_scan_errors"], 1)
        with log.open("a") as f:
            f.write(json.dumps(blocked) + "\n")
        self.assertEqual(r._observation(log)["status"], "preflight_passed")
        with log.open("a") as f:
            f.write('{"status":"blocked","reason":"OWNED_WORKER_EXITED"}\n')
        self.assertEqual(r._observation(log)["reason"], "OWNED_WORKER_EXITED")

    def test_stale_snapshot_and_malformed_records_never_claim_worker_observed(self):
        _, log, _ = r._prepare_job(self.root, self.checkout, self.python)
        entries = [
            {"status": "blocked", "error_type": "unexpected private text"},
            {"status": "starting", "checks": {"environment": "ok"}},
            {"schema_version": "1", "workers": {"daemon-a": {"phase": "idle", "freshness": "stale"}}},
            {"schema_version": "1", "workers": []},
            {"schema_version": "1", "workers": {"daemon-a": []}},
        ]
        log.write_text("\n".join(map(json.dumps, entries)) + "\n{")
        result = r._observation(log)
        self.assertEqual(result["status"], "preflight_passed")
        self.assertEqual(result["last_watchdog_error"], "UNKNOWN_SCAN_ERROR")
        self.assertNotIn("private text", json.dumps(result))
        log.write_text('{"status":"blocked","error_type":"OperationalError"}\n')
        self.assertEqual(r._observation(log)["status"], "launch_requested")

    def test_readonly_inspection_requires_private_pilot_log_and_does_not_claim_liveness(self):
        _, log, _ = r._prepare_job(self.root, self.checkout, self.python)
        log.write_text('{"status":"starting","checks":{"environment":"ok"}}\n')
        result = r.inspect_startup_log(self.root, log)
        self.assertEqual(result["status"], "preflight_passed")
        self.assertFalse(result["running_verified"])
        with self.assertRaisesRegex(RuntimeBlocked, "INVALID_STARTUP_LOG_PATH"):
            r.inspect_startup_log(self.root, self.root / "other.jsonl")
        log.chmod(0o644)
        with self.assertRaisesRegex(RuntimeBlocked, "UNSAFE_STARTUP_LOG"):
            r.inspect_startup_log(self.root, log)

    def test_wait_for_observation_continues_after_transient_scan_error(self):
        transient = {"status": "preflight_passed", "last_watchdog_error": "OperationalError"}
        recovered = {"status": "worker_observed", "watchdog_scan_errors": 1}
        with patch.object(r, "_observation", side_effect=[transient, recovered]), \
             patch.object(r.time, "monotonic", side_effect=[0, 0]), patch.object(r.time, "sleep"):
            self.assertEqual(r._wait_for_observation(self.root / "fixture", 5), recovered)
