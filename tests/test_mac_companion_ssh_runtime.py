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
