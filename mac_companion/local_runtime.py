"""Explicit, foreground read-only Mac pilot. No installer or model dispatch.

A, watchdog and status mirror have separate worker threads. This is not a
launchd service, a process supervisor, or a security boundary against other
processes owned by the same local account.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from mac_companion import daemon, watchdog, status_sync
from mac_companion.cloud_probe import verify_control
from mac_companion.runner import DEFAULT_CLI
from mac_companion.tools import run_readonly_operation, bridge_health, bridge_flags
from mac_orchestrator import daemon as orchestrator_daemon

LOG = logging.getLogger("m6.local_runtime")


class RuntimeBlocked(ValueError):
    def __init__(self, reason, *, checks=None, conflicts=None):
        super().__init__(reason)
        self.checks = checks or {}
        self.conflicts = conflicts or []


def state_root():
    return Path.home() / "Library" / "Application Support" / "M6 EDA Agent"


def _private_directory(path, *, create=False):
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.exists() and not path.is_symlink():
        return
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077):
        raise RuntimeBlocked("STATE_DIRECTORY_NOT_PRIVATE")


def _console_session():
    try:
        return os.stat("/dev/console").st_uid == os.getuid()
    except OSError:
        return False


_LEGACY_MODULE = re.compile(
    r"(?:^|\s)-m\s+(mac_companion\.(?:daemon|watchdog|status_sync|cloud_probe|local_runtime))(?=\s|$)"
)
_PYTHON_COMMAND = re.compile(r"(?:^|/)[Pp]ython(?:[0-9]+(?:\.[0-9]+)*)?(?=\s|$)")


def existing_workers():
    """Advisory process scan; return only same-user matching module names/PIDs."""
    try:
        p = subprocess.run(
            ["/bin/ps", "-axww", "-o", "uid=", "-o", "pid=", "-o", "command="],
            capture_output=True, text=True, check=False, timeout=8,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeBlocked("PROCESS_SCAN_UNAVAILABLE") from exc
    if p.returncode != 0 or not p.stdout.strip():
        raise RuntimeBlocked("PROCESS_SCAN_UNAVAILABLE")
    matches = []
    parsed = 0
    for line in p.stdout.splitlines():
        fields = line.strip().split(None, 2)
        if len(fields) != 3 or not fields[0].isdigit() or not fields[1].isdigit():
            continue
        parsed += 1
        uid, pid, command = int(fields[0]), int(fields[1]), fields[2]
        if uid != os.getuid() or pid == os.getpid():
            continue
        match = _LEGACY_MODULE.search(command)
        if match and _PYTHON_COMMAND.search(command[:match.start()]):
            matches.append({"pid": pid, "module": match.group(1)})
    if not parsed:
        raise RuntimeBlocked("PROCESS_SCAN_UNAVAILABLE")
    return sorted(matches, key=lambda x: x["pid"])


def _prepare_private_directory(path):
    """Tighten only the explicit dedicated directory; never follow symlinks."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise RuntimeBlocked("STATE_DIRECTORY_NOT_PRIVATE")
        if stat.S_IMODE(info.st_mode) != 0o700:
            os.fchmod(fd, 0o700)
    finally:
        os.close(fd)
    _private_directory(path)


def _state_files(root):
    """Refuse unsafe existing state entries without touching their contents."""
    paths = [root / "runtime-status.json", root / "foreground-runtime.lock"]
    for database in (root / "supervisor.sqlite3", root / "delivery.sqlite3",
                     root / "cloud-probe" / "ledger.sqlite3"):
        paths.extend(Path(str(database) + suffix) for suffix in ("", "-wal", "-shm", "-journal"))
    for path in paths:
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1):
            raise RuntimeBlocked("UNSAFE_STATE_FILE")


def _doctor_diagnostic(result, attempts):
    """Keep bounded scalar evidence; never include raw output or local paths."""
    if not isinstance(result, dict):
        result = {}
    status = result.get("status")
    evidence = {
        "execution_status": status if status in ("success", "command_failed", "unavailable",
                                                "timeout", "local_error") else "unknown",
        "attempts": attempts,
        "tmpdir_present": bool(os.environ.get("TMPDIR")),
        **bridge_flags(result),
    }
    for name in ("exit_code", "elapsed_ms", "timeout_seconds"):
        value = result.get(name)
        evidence[name] = value if type(value) is int else None
    return evidence


def _ensure_bridge(cli, *, prepare_local):
    attempts = 1
    result = run_readonly_operation("eda.doctor", {}, timeout=8)
    if bridge_health(result) == "healthy":
        return "healthy"

    def failure(reason):
        return RuntimeBlocked(reason, checks={"eda_doctor": _doctor_diagnostic(result, attempts)})

    if not prepare_local:
        raise failure("EDA_BRIDGE_NOT_HEALTHY")
    app = cli.parents[2]
    try:
        opened = subprocess.run(
            ["/usr/bin/open", "-g", "-a", str(app)], capture_output=True,
            check=False, timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise failure("EDA_LAUNCH_FAILED") from exc
    if opened.returncode != 0:
        raise failure("EDA_LAUNCH_FAILED")
    # No restart or project open: LaunchServices may activate an existing app.
    for _ in range(4):
        time.sleep(2)
        attempts += 1
        result = run_readonly_operation("eda.doctor", {}, timeout=8)
        if bridge_health(result) == "healthy":
            return "healthy_after_open"
    raise failure("EDA_BRIDGE_NOT_HEALTHY")

def _aqua_session():
    try:
        result = subprocess.run(["/bin/launchctl", "managername"],
                                capture_output=True, text=True, check=False, timeout=8)
        return result.returncode == 0 and result.stdout.strip() == "Aqua"
    except (OSError, subprocess.SubprocessError):
        return False


def preflight(root, *, prepare_local=False, require_aqua=False, allow_bridge_degraded=False):
    """One report for prerequisites. Never start workers when any check fails."""
    checks = {}
    conflicts = []
    failures = []

    def passed(name, value="ok"):
        checks[name] = value

    def blocked(name, reason):
        checks[name] = reason
        failures.append(reason)

    # Unsupported environments must not invoke local EDA, gh or process scan.
    if sys.platform != "darwin":
        blocked("environment", "MACOS_REQUIRED")
    elif os.getuid() == 0:
        blocked("environment", "NON_ROOT_USER_REQUIRED")
    elif os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY") or not _console_session():
        blocked("environment", "LOCAL_GUI_TERMINAL_REQUIRED")
    elif require_aqua and not _aqua_session():
        blocked("environment", "AQUA_SESSION_REQUIRED")
    else:
        passed("environment")
    if failures:
        raise RuntimeBlocked(failures[0], checks=checks)

    try:
        conflicts = existing_workers()
        if conflicts:
            blocked("existing_workers", "EXISTING_WORKERS_DETECTED")
        else:
            passed("existing_workers")
    except RuntimeBlocked as exc:
        blocked("existing_workers", str(exc))

    try:
        _private_directory(root)
        _private_directory(root / "cloud-probe")
        _state_files(root)
        passed("state_directory")
    except (RuntimeBlocked, OSError) as exc:
        reason = str(exc) if isinstance(exc, RuntimeBlocked) else "STATE_CHECK_FAILED"
        # Permission-only repair is allowed later, after all other prerequisites pass.
        blocked("state_directory", reason)

    cli = Path(DEFAULT_CLI)
    if not cli.is_file() or not os.access(cli, os.X_OK):
        blocked("eda_cli", "EDA_CLI_UNAVAILABLE")
    else:
        passed("eda_cli")
    gh = shutil.which("gh")
    if not gh or not Path(gh).is_absolute():
        blocked("github_cli", "GITHUB_CLI_UNAVAILABLE")
    else:
        passed("github_cli")
        try:
            verify_control()
            passed("control_repository")
        except Exception:
            blocked("control_repository", "CONTROL_REPOSITORY_UNAVAILABLE")

    # Repair only an owned, actual dedicated directory, never an arbitrary file.
    # A symlink, foreign owner, or unsafe state file remains a hard blocker.
    if (prepare_local and failures == ["STATE_DIRECTORY_NOT_PRIVATE"]
            and checks.get("existing_workers") == "ok"):
        try:
            for directory in (root, root / "cloud-probe"):
                _prepare_private_directory(directory)
            _state_files(root)
            failures.clear()
            passed("state_directory", "private_prepared")
        except (RuntimeBlocked, OSError):
            checks["state_directory"] = "STATE_PREPARATION_FAILED"
            failures[:] = ["STATE_PREPARATION_FAILED"]

    if checks.get("eda_cli") == "ok":
        try:
            passed("eda_bridge", _ensure_bridge(cli, prepare_local=prepare_local and not failures))
        except (RuntimeBlocked, OSError, ValueError) as exc:
            reason = str(exc) if isinstance(exc, RuntimeBlocked) else "EDA_DOCTOR_FAILED"
            if isinstance(exc, RuntimeBlocked) and "eda_doctor" in exc.checks:
                checks["eda_doctor"] = exc.checks["eda_doctor"]
            # Only this explicit read-only discovery pilot can proceed with
            # an unhealthy Bridge. All other prerequisites remain mandatory.
            if (allow_bridge_degraded and not failures and
                    reason in ("EDA_BRIDGE_NOT_HEALTHY", "EDA_LAUNCH_FAILED")):
                passed("eda_bridge", "degraded_readonly_discovery")
                checks["eda_bridge_reason"] = reason
            else:
                blocked("eda_bridge", reason)
    else:
        checks["eda_bridge"] = "not_checked"

    if failures:
        raise RuntimeBlocked(failures[0], checks=checks, conflicts=conflicts)
    return checks


@contextmanager
def runtime_lock(root):
    """One launcher per state root; does not fence legacy standalone workers."""
    _private_directory(root, create=True)
    lock = root / "foreground-runtime.lock"
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077):
            raise RuntimeBlocked("INVALID_RUNTIME_LOCK")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeBlocked("RUNTIME_ALREADY_RUNNING") from exc
        yield
    finally:
        os.close(fd)


def _mirror(path, stop):
    while not stop.is_set():
        if not path.is_file():
            stop.wait(5)
            continue
        try:
            result = status_sync.publish_snapshot(path)
            LOG.info("status mirror %s", result["status"])
        except Exception as exc:
            LOG.warning("status mirror blocked error_type=%s", type(exc).__name__)
        stop.wait(300)


def _workers(root, stop):
    supervisor_db = root / "supervisor.sqlite3"
    delivery_db = root / "delivery.sqlite3"
    status_path = root / "runtime-status.json"
    return {
        "watchdog": lambda: watchdog.run_forever(
            supervisor_db, delivery_db, status_path, interval=30, stop=stop),
        "status-sync": lambda: _mirror(status_path, stop),
        "daemon-a": lambda: daemon.run_forever(
            root / "cloud-probe", interval=30, max_tasks=10,
            supervisor_db=supervisor_db, stop=stop),
        "daemon-b": lambda: orchestrator_daemon.run_forever(
            supervisor_db=supervisor_db, delivery_db=delivery_db,
            interval=30, max_interval=300, stop=stop),
    }


def run_foreground(root, stop, *, make_workers=_workers):
    """Stop all owned workers if one exits unexpectedly; never auto-replay tasks."""
    failures = []
    threads = []
    with runtime_lock(root):
        _private_directory(root / "cloud-probe", create=True)

        def execute(name, target):
            try:
                target()
                if not stop.is_set():
                    failures.append(name)
                    LOG.error("worker exited unexpectedly: %s", name)
            except Exception as exc:
                failures.append(name)
                LOG.error("worker failed: %s error_type=%s", name, type(exc).__name__)
            finally:
                stop.set()

        try:
            for name, target in make_workers(root, stop).items():
                if stop.is_set():
                    break
                thread = threading.Thread(target=execute, args=(name, target),
                                          name=name)
                thread.start()
                threads.append(thread)
            stop.wait()
        finally:
            stop.set()
            # Do not kill EDA or gh. An in-flight bounded poll may need to finish.
            for thread in threads:
                thread.join()
    return 2 if failures else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true",
                      help="check prerequisites only; no worker or status publication")
    mode.add_argument("--confirm-readonly", action="store_true",
                      help="start allowlisted A, local watchdog and private status mirror")
    parser.add_argument("--prepare-local", action="store_true",
                        help="with start consent, prepare owned state permissions and open EDA if needed")
    parser.add_argument("--require-aqua", action="store_true",
                        help="verify launchd GUI session for the SSH handoff")
    parser.add_argument("--allow-bridge-degraded", action="store_true",
                        help="continue only fixed read-only discovery when Bridge is unhealthy")
    args = parser.parse_args()
    if args.allow_bridge_degraded and not args.confirm_readonly:
        parser.error("--allow-bridge-degraded requires --confirm-readonly")
    if args.prepare_local and not args.confirm_readonly:
        parser.error("--prepare-local requires --confirm-readonly")
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    root = state_root()
    try:
        checks = preflight(root, prepare_local=args.prepare_local, require_aqua=args.require_aqua,
                           allow_bridge_degraded=args.allow_bridge_degraded)
        if args.check:
            print(json.dumps({"status": "ready", "workers_started": False,
                              "checks": checks}), flush=True)
            return 0
        stop = threading.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
        print(json.dumps({"status": "starting", "scope": "read_only",
                          "workers": ["daemon-a", "daemon-b", "watchdog", "status-sync"],
                          "checks": checks, "model_dispatch": False,
                          "persistent_install": False}), flush=True)
        code = run_foreground(root, stop)
        if code != 0:
            print(json.dumps({"status": "blocked", "reason": "OWNED_WORKER_EXITED",
                              "checks": checks}), flush=True)
        return code
    except (RuntimeBlocked, OSError, ValueError) as exc:
        result = {"status": "blocked",
                  "reason": str(exc) if isinstance(exc, RuntimeBlocked) else type(exc).__name__}
        if isinstance(exc, RuntimeBlocked):
            result["checks"] = exc.checks
            if exc.conflicts:
                result["conflicts"] = exc.conflicts
        print(json.dumps(result, sort_keys=True), flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
