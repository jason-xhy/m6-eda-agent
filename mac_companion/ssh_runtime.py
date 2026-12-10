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


def _prepare_job(root, checkout, executable):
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
                    or info.st_nlink != 1):
                raise runtime.RuntimeBlocked("UNSAFE_STARTUP_LOG")
            raw = handle.read(MAX_LOG + 1)
    except FileNotFoundError:
        return None
    if len(raw) > MAX_LOG:
        raise runtime.RuntimeBlocked("STARTUP_LOG_TOO_LARGE")
    starting = None
    for line in raw.splitlines():
        try:
            data = json.loads(line)
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        if data.get("status") == "blocked":
            return {"status": "blocked", "reason": data.get("reason", "GUI_WORKER_BLOCKED"),
                    "checks": data.get("checks", {}), "conflicts": data.get("conflicts", [])}
        if data.get("status") == "starting":
            starting = {"status": "preflight_passed", "checks": data.get("checks", {})}
        if starting is not None and data.get("schema_version") == "1":
            a = data.get("workers", {}).get("daemon-a", {})
            if a.get("phase") in ("polling", "idle", "degraded") and a.get("freshness") == "recent":
                return {"status": "worker_observed", "checks": starting["checks"],
                        "daemon_a": a, "model_dispatch": False}
    return starting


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


def start(root, checkout, executable, *, wait_seconds=90):
    if type(wait_seconds) is not int or not 1 <= wait_seconds <= 180:
        raise runtime.RuntimeBlocked("INVALID_WAIT")
    domain = _domain()
    service = f"{domain}/{LABEL}"
    if _launchctl("print", service).returncode == 0:
        raise runtime.RuntimeBlocked("PILOT_ALREADY_REGISTERED")
    conflicts = runtime.existing_workers()
    if conflicts:
        raise runtime.RuntimeBlocked("EXISTING_WORKERS_DETECTED", conflicts=conflicts)
    plist, stdout, stderr = _prepare_job(root, checkout, executable)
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
    parser.add_argument("--wait-seconds", type=int, default=90,
                        help="bounded startup observation; job can continue afterwards")
    args = parser.parse_args()
    try:
        if args.status:
            output = registered_status()
        else:
            output = start(runtime.state_root(), Path(__file__).resolve().parents[1],
                           Path(sys.executable).absolute(), wait_seconds=args.wait_seconds)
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
