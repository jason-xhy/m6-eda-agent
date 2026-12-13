"""Narrow read-only operations shared by CLI and MCP entry points."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from time import monotonic
from pathlib import Path

from mac_companion.protocol import validate_operation
from mac_companion.runner import DEFAULT_CLI, _argv, _redact


def _digest(text: str | bytes | None) -> str | None:
    if text is None:
        return None
    data = text if isinstance(text, bytes) else text.encode("utf-8", errors="replace")
    return hashlib.sha256(data).hexdigest()


def bridge_flags(result: dict) -> dict:
    """Extract only verified boolean doctor fields from a completed command."""
    flags = {"bridge_connected": None, "version_match": None, "result_channel": None}
    if result.get("status") != "success" or result.get("exit_code") != 0:
        return flags
    try:
        payload = json.loads(result.get("stdout_redacted", ""))
    except (TypeError, ValueError):
        return flags
    if not isinstance(payload, dict) or payload.get("ok") is False:
        return flags
    fields = payload.get("value", payload)
    if isinstance(fields, dict):
        for dest, src in (("bridge_connected", "connected"),
                          ("version_match", "versionMatch"),
                          ("result_channel", "resultChannel")):
            if type(fields.get(src)) is bool:
                flags[dest] = fields[src]
    return flags


def bridge_health(result: dict) -> str:
    flags = bridge_flags(result)
    if any(value is False for value in flags.values()):
        return "degraded"
    if all(value is True for value in flags.values()):
        return "healthy"
    return "unknown"


def _safe_environment() -> dict[str, str]:
    """Pass only runtime variables needed by a local CLI; never inherit API tokens."""
    allowed = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL")
    return {key: os.environ[key] for key in allowed if key in os.environ}


def run_readonly_operation(operation: str, parameters: dict | None = None,
                           *, timeout: int = 20) -> dict:
    """Execute one fixed, documented read-only CLI operation."""
    params = parameters or {}
    validate_operation(operation, params)
    if type(timeout) is not int or not 1 <= timeout <= 30:
        raise ValueError("timeout must be an integer from 1 to 30 seconds")
    started = monotonic()
    context = {
        "timeout_seconds": timeout,
        "ssh_session": bool(os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY")),
    }

    def evidence():
        return {**context, "elapsed_ms": max(0, round((monotonic() - started) * 1000))}

    cli = Path(DEFAULT_CLI)
    if not cli.is_absolute() or not cli.is_file():
        return {
            **evidence(),
            "operation": operation,
            "status": "unavailable",
            "exit_code": None,
            "error": "configured EDA CLI path unavailable",
        }
    try:
        result = subprocess.run(
            _argv({"operation": operation, "parameters": params}, str(cli)),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            shell=False,
            cwd="/",
            env=_safe_environment(),
        )
    except subprocess.TimeoutExpired as exc:
        return {
            **evidence(),
            "operation": operation,
            "status": "timeout",
            "exit_code": None,
            "stdout_sha256": _digest(exc.output),
            "stderr_sha256": _digest(exc.stderr),
            "error": "EDA CLI operation timed out",
        }
    except OSError:
        return {
            **evidence(),
            "operation": operation,
            "status": "local_error",
            "exit_code": None,
            "error": "unable to launch configured EDA CLI",
        }
    stdout = result.stdout or ""
    stderr = result.stderr or ""
    return {
        **evidence(),
        "operation": operation,
        "status": "success" if result.returncode == 0 else "command_failed",
        "exit_code": result.returncode,
        "stdout_sha256": _digest(stdout),
        "stderr_sha256": _digest(stderr),
        "stdout_redacted": _redact(stdout)[:12_000],
        "stderr_redacted": _redact(stderr)[:3_000],
    }


def companion_health() -> dict:
    """Check only CLI version and Bridge health; never targets an EDA project."""
    version = run_readonly_operation("eda.version")
    doctor = run_readonly_operation("eda.doctor")
    health = bridge_health(doctor)
    if version["status"] != "success" or doctor["status"] != "success":
        health = "degraded"
    return {
        "status": health,
        "version_check": version,
        "bridge_check": doctor,
        "project_accessed": False,
        "read_only": True,
    }


def companion_eda_invoke_help() -> dict:
    """Read the installed CLI invoke syntax; does not execute JavaScript."""
    return run_readonly_operation("eda.invoke_help")


def companion_eda_functions_help() -> dict:
    """Read the installed CLI functions syntax; does not inspect any session."""
    return run_readonly_operation("eda.functions_help")


def companion_eda_doc_api(class_name: str, method_name: str | None = None) -> dict:
    """Query the installed EDA API reference. Does not invoke the documented API."""
    params = {"class_name": class_name}
    if method_name is not None:
        params["method_name"] = method_name
    return run_readonly_operation("eda.doc_api", params)
