"""SSH entry point for a temporary, same-user Aqua-domain read-only pilot.

No sudo, root job, TCC changes, shell command from the cloud, persistent
LaunchAgent, or automatic restart. A GUI login is required; bootstrapping an
already logged-in user's domain may still be denied by the OS. Fail closed.
"""
from __future__ import annotations

import argparse
import json
import os
import plistlib
import re
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mac_companion import local_runtime as runtime

LABEL = "io.m6eda.factory.readonly-pilot"
SAFE_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
MAX_LOG = 128 * 1024


def _launchctl(*args):
    try:
        return subprocess.run(["/bin/launchctl", *args], capture_output=True,
                              text=True, check=False, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        raise runtime.RuntimeBlocked("LAUNCHCTL_UNAVAILABLE") from exc


def _domain():
    if sys.platform != "darwin":
        raise runtime.RuntimeBlocked("MACOS_REQUIRED")
    if os.getuid() == 0:
        raise runtime.RuntimeBlocked("NON_ROOT_USER_REQUIRED")
    if not runtime._console_session():
        raise runtime.RuntimeBlocked("GUI_LOGIN_REQUIRED")
    domain = f"gui/{os.getuid()}"
    if _launchctl("print", domain).returncode != 0:
        raise runtime.RuntimeBlocked("GUI_DOMAIN_UNAVAILABLE")
    return domain


def _prepare_job(root, checkout, executable, *, allow_bridge_degraded=False):
    """Only explicit local paths and fixed arguments, no inherited secrets."""
    if not checkout.is_absolute() or not (checkout / "mac_companion/local_runtime.py").is_file():
        raise runtime.RuntimeBlocked("INVALID_CHECKOUT")
    if not executable.is_absolute() or not executable.is_file() or not os.access(executable, os.X_OK):
        raise runtime.RuntimeBlocked("INVALID_PYTHON")
    runtime._prepare_private_directory(root)
    store = root / "ssh-pilot"
    runtime._prepare_private_directory(store)
    run = Path(tempfile.mkdtemp(prefix="run-", dir=store))
    stdout, stderr = run / "stdout.jsonl", run / "stderr.log"
    for path in (stdout, stderr):
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        os.close(fd)
    plist = run / "pilot.plist"
    value = {
        "Label": LABEL,
        "ProgramArguments": [str(executable), "-u", "-m", "mac_companion.local_runtime",
                             "--confirm-readonly", "--prepare-local", "--require-aqua"],
        "WorkingDirectory": str(checkout),
        "EnvironmentVariables": {"HOME": str(Path.home()), "PATH": SAFE_PATH},
        "RunAtLoad": True,
        "KeepAlive": False,
        "LimitLoadToSessionType": "Aqua",
        "StandardOutPath": str(stdout), "StandardErrorPath": str(stderr),
        "Umask": 0o077,
    }
    if allow_bridge_degraded:
        value["ProgramArguments"].append("--allow-bridge-degraded")
    fd = os.open(plist, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as handle:
        plistlib.dump(value, handle)
        handle.flush()
        os.fsync(handle.fileno())
    return plist, stdout, stderr


def _observation(stdout):
    """Read only the child startup JSON and bounded status observations."""
    try:
        fd = os.open(stdout, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077):
                raise runtime.RuntimeBlocked("UNSAFE_STARTUP_LOG")
            raw = handle.read(MAX_LOG + 1)
    except FileNotFoundError:
        return None
    if len(raw) > MAX_LOG:
        raise runtime.RuntimeBlocked("STARTUP_LOG_TOO_LARGE")
    observation = None
    checks = None
    scan_errors = 0
    last_error = None
    for line in raw.splitlines():
        try:
            data = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        if data.get("status") == "blocked":
            reason = data.get("reason")
            if isinstance(reason, str) and re.fullmatch(r"[A-Za-z0-9_]{1,80}", reason):
                # Only the launcher's explicit reason denotes a terminal
                # startup/worker-group failure. The old watchdog emitted
                # {"status":"blocked","error_type":...} for one failed scan.
                return {"status": "blocked", "reason": reason,
                        "checks": data.get("checks", {}), "conflicts": data.get("conflicts", [])}
            scan_errors += 1
            error = data.get("error_type")
            last_error = (error if isinstance(error, str) and
                          re.fullmatch(r"[A-Za-z0-9_]{1,80}", error) else "UNKNOWN_SCAN_ERROR")
            # A later failed scan supersedes the earlier observation of
            # A, but is not proof the worker group exited.
            if checks is not None:
                observation = {"status": "preflight_passed", "checks": checks}
            continue
        if data.get("status") == "starting":
            checks = data.get("checks", {})
            observation = {"status": "preflight_passed", "checks": checks}
        if checks is not None and data.get("schema_version") == "1":
            workers = data.get("workers")
            a = workers.get("daemon-a") if isinstance(workers, dict) else None
            observation = {"status": "preflight_passed", "checks": checks}
            if (isinstance(a, dict) and a.get("phase") in ("polling", "idle", "degraded")
                    and a.get("freshness") == "recent"):
                observation = {"status": "worker_observed", "checks": checks,
                               "daemon_a": a, "model_dispatch": False}
    if scan_errors:
        if observation is None:
            observation = {"status": "launch_requested"}
        observation.update({"watchdog_scan_errors": scan_errors,
                            "last_watchdog_error": last_error})
    return observation


def inspect_startup_log(root, path):
    """Read a prior pilot log without starting, stopping or querying launchd."""
    store = root / "ssh-pilot"
    if (not path.is_absolute() or path.name != "stdout.jsonl"
            or path.parent.parent != store
            or not re.fullmatch(r"run-[A-Za-z0-9_-]{6,32}", path.parent.name)):
        raise runtime.RuntimeBlocked("INVALID_STARTUP_LOG_PATH")
    for directory in (root, store, path.parent):
        runtime._private_directory(directory)
    result = _observation(path)
    return {**(result or {"status": "unobserved"}), "running_verified": False}


def _wait_for_observation(stdout, wait_seconds):
    deadline = time.monotonic() + wait_seconds
    last = None
    while True:
        last = _observation(stdout)
        if last and last["status"] in ("blocked", "worker_observed"):
            return last
        if time.monotonic() >= deadline:
            return last or {"status": "launch_requested"}
        time.sleep(1)


def _stopped_pilot_path(root, registration):
    """Recognize only our exact exited temporary job and its own private plist."""
    if not isinstance(registration, str):
        raise runtime.RuntimeBlocked("PILOT_RECOVERY_NOT_VERIFIED")
    def field(name):
        values = re.findall(r"(?m)^\s*" + re.escape(name) + r" = ([^\r\n]+)$", registration)
        return values[0].strip() if len(values) == 1 else None
    if (field("state") != "not running" or field("active count") != "0"
            or field("last exit code") != "2"
            or re.search(r"(?m)^\s*pid\s*=", registration)):
        raise runtime.RuntimeBlocked("PILOT_RECOVERY_NOT_VERIFIED")
    value = field("path")
    if value is None:
        raise runtime.RuntimeBlocked("PILOT_RECOVERY_NOT_VERIFIED")
    plist = Path(value)
    store = root / "ssh-pilot"
    if (plist.name != "pilot.plist" or plist.parent.parent != store
            or not re.fullmatch(r"run-[A-Za-z0-9_-]{6,32}", plist.parent.name)):
        raise runtime.RuntimeBlocked("PILOT_RECOVERY_NOT_VERIFIED")
    for path in (root, store, plist.parent):
        runtime._private_directory(path)
    fd = os.open(plist, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077):
            raise runtime.RuntimeBlocked("PILOT_RECOVERY_NOT_VERIFIED")
        raw = handle.read(16_385)
    if len(raw) > 16_384:
        raise runtime.RuntimeBlocked("PILOT_RECOVERY_NOT_VERIFIED")
    try:
        config = plistlib.loads(raw)
    except (ValueError, plistlib.InvalidFileException, TypeError, OverflowError) as exc:
        raise runtime.RuntimeBlocked("PILOT_RECOVERY_NOT_VERIFIED") from exc
    stdout = plist.parent / "stdout.jsonl"
    if not isinstance(config, dict):
        raise runtime.RuntimeBlocked("PILOT_RECOVERY_NOT_VERIFIED")
    args = config.get("ProgramArguments")
    expected = ["-u", "-m", "mac_companion.local_runtime",
                "--confirm-readonly", "--prepare-local", "--require-aqua"]
    if (config.get("Label") != LABEL or config.get("KeepAlive") is not False
            or config.get("RunAtLoad") is not True
            or config.get("LimitLoadToSessionType") != "Aqua"
            or config.get("StandardOutPath") != str(stdout)
            or config.get("StandardErrorPath") != str(plist.parent / "stderr.log")
            or not isinstance(args, list) or not args
            or not isinstance(args[0], str) or not Path(args[0]).is_absolute()
            or args[1:] not in (expected, expected + ["--allow-bridge-degraded"])):
        raise runtime.RuntimeBlocked("PILOT_RECOVERY_NOT_VERIFIED")
    observation = _observation(stdout)
    if (not observation or observation.get("status") != "blocked"
            or observation.get("reason") not in ("EDA_BRIDGE_NOT_HEALTHY", "EDA_LAUNCH_FAILED")
            or observation.get("checks", {}).get("environment") != "ok"
            or observation.get("checks", {}).get("existing_workers") != "ok"):
        raise runtime.RuntimeBlocked("PILOT_RECOVERY_NOT_VERIFIED")
    # Verify this is a preflight failure, not a later crash or a run that
    # already started workers. Only bounded, private log bytes are read.
    fd = os.open(stdout, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077):
            raise runtime.RuntimeBlocked("PILOT_RECOVERY_NOT_VERIFIED")
        log = handle.read(MAX_LOG + 1)
    if len(log) > MAX_LOG:
        raise runtime.RuntimeBlocked("PILOT_RECOVERY_NOT_VERIFIED")
    for line in log.splitlines():
        try:
            item = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(item, dict) and (item.get("status") == "starting"
                                       or item.get("schema_version") == "1"):
            raise runtime.RuntimeBlocked("PILOT_RECOVERY_NOT_VERIFIED")
    return plist


def _recover_blocked(root, service, registration):
    """Explicitly requested cleanup of our inactive Bridge-blocked job only."""
    with runtime.runtime_lock(root):
        path = _stopped_pilot_path(root, registration)
        conflicts = runtime.existing_workers()
        if conflicts:
            raise runtime.RuntimeBlocked("EXISTING_WORKERS_DETECTED", conflicts=conflicts)
        again = _launchctl("print", service)
        if again.returncode != 0 or _stopped_pilot_path(root, again.stdout) != path:
            raise runtime.RuntimeBlocked("PILOT_RECOVERY_NOT_VERIFIED")
        removed = _launchctl("bootout", service)
        if removed.returncode != 0 or _launchctl("print", service).returncode == 0:
            raise runtime.RuntimeBlocked("PILOT_RECOVERY_FAILED")


def start(root, checkout, executable, *, wait_seconds=90,
          recover_blocked=False, allow_bridge_degraded=False):
    if type(wait_seconds) is not int or not 1 <= wait_seconds <= 180:
        raise runtime.RuntimeBlocked("INVALID_WAIT")
    domain = _domain()
    service = f"{domain}/{LABEL}"
    registered = _launchctl("print", service)
    if registered.returncode == 0:
        if not recover_blocked:
            raise runtime.RuntimeBlocked("PILOT_ALREADY_REGISTERED")
        _recover_blocked(root, service, registered.stdout)
    conflicts = runtime.existing_workers()
    if conflicts:
        raise runtime.RuntimeBlocked("EXISTING_WORKERS_DETECTED", conflicts=conflicts)
    plist, stdout, stderr = _prepare_job(root, checkout, executable,
                                         allow_bridge_degraded=allow_bridge_degraded)
    # One bootstrap only; a failed acknowledgement is not proof of absence.
    # Do not kickstart/bootout/retry automatically.
    result = _launchctl("bootstrap", domain, str(plist))
    if result.returncode != 0 and _launchctl("print", service).returncode != 0:
        raise runtime.RuntimeBlocked("GUI_BOOTSTRAP_FAILED")
    observation = _wait_for_observation(stdout, wait_seconds)
    return {**observation, "service": service, "stdout_log": str(stdout),
            "stderr_log": str(stderr), "persistent_install": False,
            "auto_restart": False}


def registered_status():
    service = f"{_domain()}/{LABEL}"
    result = _launchctl("print", service)
    return {"status": "registered" if result.returncode == 0 else "unobserved",
            "service": service, "running_verified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--confirm-readonly", action="store_true",
                      help="start a temporary read-only job in the logged-in GUI domain")
    mode.add_argument("--status", action="store_true", help="query registration, not liveness")
    mode.add_argument("--inspect-log", type=Path,
                      help="inspect one prior private pilot startup log, not current liveness")
    parser.add_argument("--wait-seconds", type=int, default=90,
                        help="bounded startup observation; job can continue afterwards")
    parser.add_argument("--recover-blocked", action="store_true",
                        help="replace only a verified inactive prior Bridge-blocked pilot")
    parser.add_argument("--allow-bridge-degraded", action="store_true",
                        help="allow fixed read-only discovery while Bridge is unavailable")
    args = parser.parse_args()
    if (args.recover_blocked or args.allow_bridge_degraded) and not args.confirm_readonly:
        parser.error("recovery and degraded discovery require --confirm-readonly")
    try:
        if args.status:
            output = registered_status()
        elif args.inspect_log is not None:
            output = inspect_startup_log(runtime.state_root(), args.inspect_log.expanduser())
        else:
            output = start(runtime.state_root(), Path(__file__).resolve().parents[1],
                           Path(sys.executable).absolute(), wait_seconds=args.wait_seconds,
                           recover_blocked=args.recover_blocked,
                           allow_bridge_degraded=args.allow_bridge_degraded)
        print(json.dumps(output, sort_keys=True), flush=True)
        return 2 if output["status"] == "blocked" else 0
    except (runtime.RuntimeBlocked, OSError, ValueError) as exc:
        result = {"status": "blocked", "reason": str(exc) if isinstance(exc, runtime.RuntimeBlocked)
                  else type(exc).__name__}
        if isinstance(exc, runtime.RuntimeBlocked) and exc.conflicts:
            result["conflicts"] = exc.conflicts
        print(json.dumps(result, sort_keys=True), flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
