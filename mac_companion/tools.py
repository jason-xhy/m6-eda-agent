"""Narrow read-only operations shared by CLI and MCP entry points."""
from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path

from mac_companion.protocol import validate_operation
from mac_companion.runner import DEFAULT_CLI, _argv, _redact


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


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
    cli = Path(DEFAULT_CLI)
    if not cli.is_absolute() or not cli.is_file():
        return {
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
    except subprocess.TimeoutExpired:
        return {
            "operation": operation,
            "status": "timeout",
            "exit_code": None,
            "error": "EDA CLI operation timed out",
        }
    stdout = result.stdout or ""
    stderr = result.stderr or ""
    return {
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
    healthy = version["status"] == "success" and doctor["status"] == "success"
    return {
        "status": "healthy" if healthy else "degraded",
        "version_check": version,
        "bridge_check": doctor,
        "project_accessed": False,
        "read_only": True,
    }


def companion_eda_doc_api(class_name: str, method_name: str | None = None) -> dict:
    """Query the installed EDA API reference. Does not invoke the documented API."""
    params = {"class_name": class_name}
    if method_name is not None:
        params["method_name"] = method_name
    return run_readonly_operation("eda.doc_api", params)
