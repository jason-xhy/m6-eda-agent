import json
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from mac_companion import local_runtime as r


class LocalRuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "state"
        self.root.mkdir(mode=0o700)
        self.actual_workers = r.existing_workers
        self.actual_console = r._console_session
        console = patch.object(r, "_console_session", return_value=True)
        workers = patch.object(r, "existing_workers", return_value=[])
        self.console = console.start()
        self.workers = workers.start()
        self.addCleanup(console.stop)
        self.addCleanup(workers.stop)

    def test_lock_is_exclusive_and_released(self):
        with r.runtime_lock(self.root):
            with self.assertRaisesRegex(r.RuntimeBlocked, "RUNTIME_ALREADY_RUNNING"):
                with r.runtime_lock(self.root):
                    pass
        with r.runtime_lock(self.root):
            self.assertTrue((self.root / "foreground-runtime.lock").exists())

    def test_public_directory_and_symlink_lock_rejected(self):
        self.root.chmod(0o755)
        with self.assertRaisesRegex(r.RuntimeBlocked, "STATE_DIRECTORY_NOT_PRIVATE"):
            with r.runtime_lock(self.root):
                pass
        self.root.chmod(0o700)
        target = self.root / "target"
        target.write_text("preserve")
        (self.root / "foreground-runtime.lock").symlink_to(target)
        with self.assertRaises(OSError):
            with r.runtime_lock(self.root):
                pass
        self.assertEqual(target.read_text(), "preserve")

    def test_unexpected_worker_exit_stops_group(self):
        stop = threading.Event()
        def exits():
            return
        self.assertEqual(r.run_foreground(self.root, stop,
                         make_workers=lambda *_: {"test": exits}), 2)
        self.assertTrue(stop.is_set())

    def test_normal_shutdown_joins_owned_workers(self):
        stop = threading.Event()
        both = threading.Barrier(2, timeout=3)
        finished = []
        def first():
            both.wait()
            stop.wait(3)
            finished.append("first")
        def second():
            both.wait()
            stop.set()
            finished.append("second")
        code = r.run_foreground(self.root, stop,
                    make_workers=lambda *_: {"first": first, "second": second})
        self.assertEqual(code, 0)
        self.assertCountEqual(finished, ["first", "second"])

    def test_worker_exception_stops_and_returns_failure(self):
        stop = threading.Event()
        def fail():
            raise RuntimeError("fixture")
        self.assertEqual(r.run_foreground(self.root, stop,
                         make_workers=lambda *_: {"test": fail}), 2)

    def test_fixed_worker_scope_and_shared_state(self):
        stop = threading.Event()
        with patch.object(r.daemon, "run_forever") as a, \
             patch.object(r.watchdog, "run_forever") as w, patch.object(r, "_mirror") as m, patch.object(r.orchestrator_daemon, "run_forever") as b:
            jobs = r._workers(self.root, stop)
            self.assertEqual(set(jobs), {"daemon-a", "watchdog", "status-sync", "daemon-b"})
            for job in jobs.values():
                job()
            self.assertEqual(a.call_args.args[0], self.root / "cloud-probe")
            self.assertEqual(a.call_args.kwargs["supervisor_db"], w.call_args.args[0])
            self.assertEqual(w.call_args.args[2], m.call_args.args[0])
            self.assertIs(a.call_args.kwargs["stop"], stop)
            jobs["daemon-b"]()
            self.assertEqual(b.call_args.kwargs["supervisor_db"], self.root / "supervisor.sqlite3")
            self.assertEqual(b.call_args.kwargs["delivery_db"], self.root / "delivery.sqlite3")
            self.assertIs(b.call_args.kwargs["stop"], stop)

    def test_preflight_refuses_nonmac_root_ssh_and_unavailable_tools(self):
        with patch.object(r.sys, "platform", "linux"):
            with self.assertRaisesRegex(r.RuntimeBlocked, "MACOS_REQUIRED"):
                r.preflight(self.root)
        with patch.object(r.sys, "platform", "darwin"), patch.object(r.os, "getuid", return_value=0):
            with self.assertRaisesRegex(r.RuntimeBlocked, "NON_ROOT"):
                r.preflight(self.root)
        with patch.object(r.sys, "platform", "darwin"), patch.dict(os.environ, {"SSH_TTY": "x"}):
            with self.assertRaisesRegex(r.RuntimeBlocked, "GUI_TERMINAL"):
                r.preflight(self.root)
        with patch.object(r.sys, "platform", "darwin"), patch.dict(os.environ, {}, clear=True), \
             patch.object(r, "DEFAULT_CLI", str(self.root / "missing")), \
             patch.object(r.shutil, "which", return_value=None):
            with self.assertRaisesRegex(r.RuntimeBlocked, "EDA_CLI"):
                r.preflight(self.root)

    def test_preflight_checks_identity_and_bridge_without_installing(self):
        cli = self.root / "fixture-cli"
        cli.touch()
        cli.chmod(0o700)
        with patch.object(r.sys, "platform", "darwin"), patch.dict(os.environ, {}, clear=True), \
             patch.object(r, "DEFAULT_CLI", str(cli)), \
             patch.object(r.shutil, "which", return_value=None) as which, \
             patch.object(r, "verify_control") as verify, \
             patch.object(r, "run_readonly_operation") as operation, \
             patch.object(r, "bridge_health", return_value="degraded") as health:
            with self.assertRaisesRegex(r.RuntimeBlocked, "GITHUB_CLI"):
                r.preflight(self.root)
            which.return_value = "/usr/bin/gh"
            verify.side_effect = RuntimeError("fixture")
            with self.assertRaisesRegex(r.RuntimeBlocked, "CONTROL_REPOSITORY"):
                r.preflight(self.root)
            verify.side_effect = None
            with self.assertRaisesRegex(r.RuntimeBlocked, "EDA_BRIDGE"):
                r.preflight(self.root)
            health.return_value = "healthy"
            r.preflight(self.root)
            operation.assert_called_with("eda.doctor", {}, timeout=8)
            self.assertFalse((self.root / "cloud-probe").exists())

    def test_mirror_retries_only_on_its_own_worker(self):
        stop = threading.Event()
        path = self.root / "status.json"
        path.touch()
        with patch.object(r.status_sync, "publish_snapshot",
                          side_effect=[OSError("fixture"), {"status": "published"}]) as publish, \
             patch.object(stop, "wait", side_effect=[False, True]) as wait:
            def pause(*args):
                if publish.call_count == 2:
                    stop.set()
                return stop.is_set()
            wait.side_effect = pause
            r._mirror(path, stop)
            self.assertEqual(publish.call_count, 2)

    def test_mirror_waits_for_initial_snapshot(self):
        stop = threading.Event()
        def pause(*args):
            stop.set()
            return True
        with patch.object(stop, "wait", side_effect=pause), \
             patch.object(r.status_sync, "publish_snapshot") as publish:
            r._mirror(self.root / "missing.json", stop)
            publish.assert_not_called()

    def test_main_check_and_start_are_distinct(self):
        with patch.object(r, "state_root", return_value=self.root), \
             patch.object(r, "preflight", return_value={"environment": "ok"}) as preflight, \
             patch.object(r, "run_foreground", return_value=0) as run, \
             patch.object(r.signal, "signal"), patch("builtins.print") as printer:
            with patch("sys.argv", ["local_runtime", "--check"]):
                self.assertEqual(r.main(), 0)
                self.assertFalse(json.loads(printer.call_args.args[0])["workers_started"])
                run.assert_not_called()
            with patch("sys.argv", ["local_runtime", "--confirm-readonly", "--prepare-local"]):
                self.assertEqual(r.main(), 0)
                self.assertEqual(run.call_args.args[0], self.root)
                preflight.assert_called_with(self.root, prepare_local=True, require_aqua=False,
                                             allow_bridge_degraded=False)
            preflight.side_effect = r.RuntimeBlocked("EDA_BRIDGE_NOT_HEALTHY")
            with patch("sys.argv", ["local_runtime", "--check"]):
                self.assertEqual(r.main(), 2)
                self.assertEqual(json.loads(printer.call_args.args[0])["reason"],
                                 "EDA_BRIDGE_NOT_HEALTHY")


    def test_actual_console_owner_is_checked(self):
        from types import SimpleNamespace
        with patch.object(r.os, "stat", return_value=SimpleNamespace(st_uid=os.getuid())):
            self.assertTrue(self.actual_console())
        with patch.object(r.os, "stat", return_value=SimpleNamespace(st_uid=os.getuid()+1)):
            self.assertFalse(self.actual_console())
        with patch.object(r.os, "stat", side_effect=OSError("fixture")):
            self.assertFalse(self.actual_console())

    def test_process_scan_returns_only_matching_same_user_workers(self):
        # Exercise the original parser with a mocked ps result.
        uid = os.getuid()
        output = "\n".join([
            f"{uid} {os.getpid()} python3 -m mac_companion.local_runtime --check",
            f"{uid} 98765 /opt/homebrew/bin/python3 -u -m mac_companion.daemon",
            f"{uid} 98766 /path with spaces/Python -m mac_companion.watchdog --once",
            f"{uid+1} 98767 python3 -m mac_companion.status_sync",
            f"{uid} 98768 python3 -m unrelated.module",
        ])
        with patch.object(r.subprocess, "run", return_value=Mock(returncode=0, stdout=output)):
            self.assertEqual(self.actual_workers(),
                             [{"pid": 98765, "module": "mac_companion.daemon"},
                              {"pid": 98766, "module": "mac_companion.watchdog"}])

    def test_scan_failure_blocks_instead_of_assuming_no_workers(self):
        with patch.object(r.subprocess, "run", side_effect=subprocess.TimeoutExpired("ps", 8)):
            with self.assertRaisesRegex(r.RuntimeBlocked, "PROCESS_SCAN"):
                self.actual_workers()

    def test_conflict_report_contains_pid_and_never_opens_eda(self):
        cli = self.root / "cli"
        cli.touch()
        cli.chmod(0o700)
        self.workers.return_value = [{"pid": 98765, "module": "mac_companion.daemon"}]
        with patch.object(r.sys, "platform", "darwin"), patch.dict(os.environ, {}, clear=True), \
             patch.object(r, "DEFAULT_CLI", str(cli)), \
             patch.object(r.shutil, "which", return_value="/usr/bin/gh"), \
             patch.object(r, "verify_control"), \
             patch.object(r, "_ensure_bridge", return_value="healthy") as bridge:
            with self.assertRaisesRegex(r.RuntimeBlocked, "EXISTING_WORKERS") as err:
                r.preflight(self.root, prepare_local=True)
            self.assertEqual(err.exception.conflicts[0]["pid"], 98765)
            self.assertEqual(err.exception.checks["control_repository"], "ok")
            bridge.assert_called_once_with(cli, prepare_local=False)

    def test_prepare_only_owned_private_directory_and_never_follow_symlink(self):
        self.root.chmod(0o755)
        r._prepare_private_directory(self.root)
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
        target = self.root / "target"
        target.mkdir(mode=0o755)
        alias = self.root / "alias"
        alias.symlink_to(target, target_is_directory=True)
        with self.assertRaises(OSError):
            r._prepare_private_directory(alias)
        self.assertEqual(target.stat().st_mode & 0o777, 0o755)

    def test_existing_state_file_symlink_is_blocked(self):
        target = self.root / "other"
        target.write_text("preserve")
        (self.root / "supervisor.sqlite3").symlink_to(target)
        with self.assertRaisesRegex(r.RuntimeBlocked, "UNSAFE_STATE_FILE"):
            r._state_files(self.root)
        self.assertEqual(target.read_text(), "preserve")

    def test_eda_is_opened_only_if_needed_and_ready_is_rechecked(self):
        cli = Path("/Applications/Test.app/Contents/MacOS/Test")
        with patch.object(r, "run_readonly_operation", return_value={}), \
             patch.object(r, "bridge_health", side_effect=["healthy", "degraded", "degraded", "healthy"]), \
             patch.object(r.subprocess, "run", return_value=Mock(returncode=0)) as launch, \
             patch.object(r.time, "sleep"):
            self.assertEqual(r._ensure_bridge(cli, prepare_local=True), "healthy")
            launch.assert_not_called()
            self.assertEqual(r._ensure_bridge(cli, prepare_local=True), "healthy_after_open")
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[0], ["/usr/bin/open", "-g", "-a", "/Applications/Test.app"])

    def test_eda_open_error_and_bounded_wait(self):
        cli = Path("/Applications/Test.app/Contents/MacOS/Test")
        with patch.object(r, "run_readonly_operation", return_value={}), \
             patch.object(r, "bridge_health", return_value="degraded"), \
             patch.object(r.subprocess, "run", return_value=Mock(returncode=1)) as launch, \
             patch.object(r.time, "sleep") as pause:
            with self.assertRaisesRegex(r.RuntimeBlocked, "EDA_BRIDGE"):
                r._ensure_bridge(cli, prepare_local=False)
            launch.assert_not_called()
            with self.assertRaisesRegex(r.RuntimeBlocked, "EDA_LAUNCH"):
                r._ensure_bridge(cli, prepare_local=True)
            launch.return_value = Mock(returncode=0)
            with self.assertRaisesRegex(r.RuntimeBlocked, "EDA_BRIDGE"):
                r._ensure_bridge(cli, prepare_local=True)
            self.assertEqual(pause.call_count, 4)


    def test_preflight_prepares_owned_state_permissions_and_collects_all_checks(self):
        cli = self.root / "cli"
        cli.touch()
        cli.chmod(0o700)
        self.root.chmod(0o755)
        with patch.object(r.sys, "platform", "darwin"), patch.dict(os.environ, {}, clear=True), \
             patch.object(r, "DEFAULT_CLI", str(cli)), \
             patch.object(r.shutil, "which", return_value="/usr/bin/gh"), \
             patch.object(r, "verify_control"), \
             patch.object(r, "_ensure_bridge", return_value="healthy_after_open") as bridge:
            with self.assertRaisesRegex(r.RuntimeBlocked, "STATE_DIRECTORY_NOT_PRIVATE") as error:
                r.preflight(self.root)
            self.assertEqual(error.exception.checks["eda_bridge"], "healthy_after_open")
            self.assertEqual(self.root.stat().st_mode & 0o777, 0o755)
            checks = r.preflight(self.root, prepare_local=True)
            self.assertEqual(checks["state_directory"], "private_prepared")
            self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)
            self.assertEqual((self.root / "cloud-probe").stat().st_mode & 0o777, 0o700)
            self.assertEqual(checks["control_repository"], "ok")
            bridge.assert_called_with(cli, prepare_local=True)


    def test_required_aqua_context_is_checked_before_any_local_operations(self):
        with patch.object(r.sys, "platform", "darwin"), patch.dict(os.environ, {}, clear=True), \
             patch.object(r, "_aqua_session", return_value=False), \
             patch.object(r, "verify_control") as verify, \
             patch.object(r, "run_readonly_operation") as doctor:
            with self.assertRaisesRegex(r.RuntimeBlocked, "AQUA_SESSION_REQUIRED"):
                r.preflight(self.root, require_aqua=True)
            verify.assert_not_called()
            doctor.assert_not_called()

    def test_aqua_probe_rejects_background_and_errors(self):
        with patch.object(r.subprocess, "run") as run:
            run.return_value = Mock(returncode=0, stdout="Aqua\n")
            self.assertTrue(r._aqua_session())
            self.assertEqual(run.call_args.args[0], ["/bin/launchctl", "managername"])
            run.return_value = Mock(returncode=0, stdout="Background\n")
            self.assertFalse(r._aqua_session())
            run.side_effect = OSError("fixture")
            self.assertFalse(r._aqua_session())


    def test_bridge_diagnostic_exposes_flags_not_private_output(self):
        result = {"status": "success", "exit_code": 0, "elapsed_ms": 12,
                  "timeout_seconds": 8, "stdout_redacted":
                  '{"ok":true,"value":{"connected":false,"versionMatch":true,"resultChannel":false,"secret":"PRIVATE"}}',
                  "stderr_redacted": "PRIVATE"}
        with patch.object(r, "run_readonly_operation", return_value=result):
            with self.assertRaises(r.RuntimeBlocked) as err:
                r._ensure_bridge(Path("/Applications/Test.app/Contents/MacOS/Test"),
                                 prepare_local=False)
        data = err.exception.checks["eda_doctor"]
        self.assertFalse(data["bridge_connected"])
        self.assertTrue(data["version_match"])
        self.assertFalse(data["result_channel"])
        self.assertEqual(data["attempts"], 1)
        self.assertNotIn("PRIVATE", json.dumps(data))

    def test_explicit_degraded_discovery_does_not_waive_other_prerequisites(self):
        cli = self.root / "cli"
        cli.touch()
        cli.chmod(0o700)
        diagnostic = {"execution_status": "timeout", "attempts": 5}
        with patch.object(r.sys, "platform", "darwin"), patch.dict(os.environ, {}, clear=True), \
             patch.object(r, "DEFAULT_CLI", str(cli)), \
             patch.object(r.shutil, "which", return_value="/usr/bin/gh"), \
             patch.object(r, "verify_control") as control, \
             patch.object(r, "_ensure_bridge", side_effect=r.RuntimeBlocked(
                 "EDA_BRIDGE_NOT_HEALTHY", checks={"eda_doctor": diagnostic})):
            with self.assertRaisesRegex(r.RuntimeBlocked, "EDA_BRIDGE_NOT_HEALTHY"):
                r.preflight(self.root)
            checks = r.preflight(self.root, allow_bridge_degraded=True)
            self.assertEqual(checks["eda_bridge"], "degraded_readonly_discovery")
            self.assertEqual(checks["eda_doctor"], diagnostic)
            control.side_effect = OSError("fixture")
            with self.assertRaisesRegex(r.RuntimeBlocked, "CONTROL_REPOSITORY"):
                r.preflight(self.root, allow_bridge_degraded=True)


    def test_worker_group_failure_has_explicit_terminal_reason(self):
        with patch.object(r, "state_root", return_value=self.root), \
             patch.object(r, "preflight", return_value={"environment": "ok"}), \
             patch.object(r, "run_foreground", return_value=2), \
             patch.object(r.signal, "signal"), patch("builtins.print") as printer, \
             patch("sys.argv", ["local_runtime", "--confirm-readonly"]):
            self.assertEqual(r.main(), 2)
            output = json.loads(printer.call_args.args[0])
            self.assertEqual(output["status"], "blocked")
            self.assertEqual(output["reason"], "OWNED_WORKER_EXITED")
            self.assertEqual(output["checks"], {"environment": "ok"})
