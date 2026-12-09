""""One-shot, allowlisted local runner. No shell, arbitrary commands, or EDA project access."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from mac_companion.protocol import parse_task, TaskError

DEFAULT_CLI = "/Applications/嘉立创EDA(专业版).app/Contents/MacOS/LCEDA-Pro"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode() + b"\\n"
    fd, tmp = tempfile.mkstemp(prefix=".result-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _load_processed(ledger: Path) -> set[str]:
    """Read legacy list or current object ledger; reject malformed state closed."""
    if not ledger.exists():
        return set()
    data = json.loads(ledger.read_text(encoding="utf-8"))
    if isinstance(data, list):
        ids = data
    elif isinstance(data, dict) and set(data) == {"processed_task_ids"}:
        ids = data["processed_task_ids"]
    else:
        raise TaskError("invalid task ledger format")
    if not isinstance(ids, list) or any(not isinstance(x, str) for x in ids):
        raise TaskError("invalid processed task IDs")
    return set(ids)


def _argv(task: dict, cli: str) -> list[str]:
    op, params = task["operation"], task["parameters"]
    if op == "eda.version":
        return [cli, "--version"]
    if op == "eda.doctor":
        return [cli, "doctor"]
    if op == "eda.doc_api":
        args = [cli, "doc", "api", "--class-name", params["class_name"]]
        if params.get("method_name"):
            args += ["--method-name", params["method_name"]]
        return args
    raise TaskError("operation not allowlisted")


def execute_manifest(inbox: Path, outbox: Path, *, cli: str = DEFAULT_CLI,
                     ledger: Path | None = None, timeout: int = 30) -> dict:
    started = datetime.now(timezone.utc).isoformat()
    raw = inbox.read_bytes()
    task_id = "invalid-task"
    task_digest = _sha(raw)
    try:
        task, task_digest = parse_task(raw)
        task_id = task["task_id"]
        processed = _load_processed(ledger) if ledger is not None else set()
        if task_id in processed:
            raise TaskError("task already processed")
        if not Path(cli).is_absolute() or not Path(cli).is_file():
            raise TaskError("configured CLI path unavailable")
        argv = _argv(task, cli)
        result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout,
                                check=False, shell=False, cwd="/")
        stdout = result.stdout.encode("utf-8", errors="replace")
        stderr = result.stderr.encode("utf-8", errors="replace")
        status = "success" if result.returncode == 0 else "command_failed"
        envelope = {
            "schema_version": "1", "task_id": task_id, "task_digest": task_digest,
            "requested_by_commit": task["requested_by_commit"],
            "operation": task["operation"], "started_at": started,
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "exit_code": result.returncode, "status": status,
            "stdout_sha256": _sha(stdout), "stderr_sha256": _sha(stderr),
            "stdout": result.stdout[:16_000], "stderr": result.stderr[:4_000],
        }
        if ledger is not None:
            processed.add(task_id)
            _atomic_json(ledger, {"processed_task_ids": sorted(processed)})
    except (TaskError, OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        envelope = {
            "schema_version": "1", "task_id": task_id, "task_digest": task_digest,
            "started_at": started, "completed_at": datetime.now(timezone.utc).isoformat(),
            "status": "rejected_or_error", "exit_code": None,
            "error": str(exc)[:1000],
        }
    _atomic_json(outbox, envelope)
    return envelope
