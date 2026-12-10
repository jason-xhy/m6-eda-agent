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
import shutil
import signal
import stat
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

from mac_companion import daemon, watchdog, status_sync
from mac_companion.cloud_probe import verify_control
from mac_companion.runner import DEFAULT_CLI
from mac_companion.tools import run_readonly_operation, bridge_health

LOG = logging.getLogger("m6.local_runtime")


class RuntimeBlocked(ValueError):
    pass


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


def preflight(root):
    """Read-only checks. Do not change permissions or create tasks."""
    if sys.platform != "darwin":
        raise RuntimeBlocked("MACOS_REQUIRED")
    if os.getuid() == 0:
        raise RuntimeBlocked("NON_ROOT_USER_REQUIRED")
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        raise RuntimeBlocked("LOCAL_GUI_TERMINAL_REQUIRED")
    _private_directory(root)
    _private_directory(root / "cloud-probe")
    cli = Path(DEFAULT_CLI)
    if not cli.is_file() or not os.access(cli, os.X_OK):
        raise RuntimeBlocked("EDA_CLI_UNAVAILABLE")
    gh = shutil.which("gh")
    if not gh or not Path(gh).is_absolute():
        raise RuntimeBlocked("GITHUB_CLI_UNAVAILABLE")
    try:
        verify_control()
    except Exception as exc:
        raise RuntimeBlocked("CONTROL_REPOSITORY_UNAVAILABLE") from exc
    if bridge_health(run_readonly_operation("eda.doctor", {})) != "healthy":
        raise RuntimeBlocked("EDA_BRIDGE_NOT_HEALTHY")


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
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    root = state_root()
    try:
        preflight(root)
        if args.check:
            print(json.dumps({"status": "ready", "workers_started": False}), flush=True)
            return 0
        stop = threading.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: stop.set())
        print(json.dumps({"status": "starting", "scope": "read_only",
                          "workers": ["daemon-a", "watchdog", "status-sync"],
                          "model_dispatch": False, "persistent_install": False}), flush=True)
        return run_foreground(root, stop)
    except (RuntimeBlocked, OSError, ValueError) as exc:
        print(json.dumps({"status": "blocked",
                          "reason": str(exc) if isinstance(exc, RuntimeBlocked)
                          else type(exc).__name__}), flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
