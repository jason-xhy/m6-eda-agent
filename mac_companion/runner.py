"""One-shot allowlisted local runner; no shell, arbitrary commands, or EDA project access."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from mac_companion.protocol import parse_task, TaskError

DEFAULT_CLI = "/Applications/嘉立创EDA(专业版).app/Contents/MacOS/LCEDA-Pro"
_SECRET_PATTERNS = (
    re.compile(r"(?i)(authorization\s*[:=]\s*(?:bearer|token)\s+)[^\s,;]+"),
    re.compile(r"(?i)((?:api[_-]?key|access[_-]?token|refresh[_-]?token|token|password)\s*[:=]\s*)[^\s,;]+"),
)


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _redact(text: str) -> str:
    """Conservative output sanitizer; raw output hashes remain available for local audit."""
    home = str(Path.home())
    if home and home != "/":
        text = text.replace(home, "<HOME>")
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(r"\1<REDACTED>", text)
    return text


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode() + b"\n"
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


def _ensure_ledger(db) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS tasks (
        task_id TEXT PRIMARY KEY,
        task_digest TEXT NOT NULL,
        status TEXT NOT NULL,
        claimed_at TEXT NOT NULL,
        result_path TEXT,
        result_sha256 TEXT
    )""")
    columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
    if "result_path" not in columns:
        db.execute("ALTER TABLE tasks ADD COLUMN result_path TEXT")
    if "result_sha256" not in columns:
        db.execute("ALTER TABLE tasks ADD COLUMN result_sha256 TEXT")


def _claim_task(ledger: Path, task_id: str, task_digest: str) -> dict:
    """Atomically claim a task or return an executed result awaiting publication."""
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(ledger, timeout=10)) as db, db:
        db.execute("PRAGMA journal_mode=WAL")
        _ensure_ledger(db)
        row = db.execute(
            "SELECT task_digest, status, result_path, result_sha256 FROM tasks WHERE task_id=?",
            (task_id,),
        ).fetchone()
        if row:
            old_digest, status, result_path, result_sha256 = row
            if old_digest != task_digest:
                raise TaskError("task ID reused with a different manifest")
            if status in {"executed", "publish_ready", "publish_unknown"} and result_path and result_sha256:
                return {"status": "executed", "result_path": result_path,
                        "result_sha256": result_sha256}
            if status in {"published", "completed"}:
                raise TaskError("task already claimed or processed")
            raise TaskError("task already claimed; local recovery required")
        db.execute(
            "INSERT INTO tasks (task_id, task_digest, status, claimed_at) "
            "VALUES (?, ?, 'claimed', ?)",
            (task_id, task_digest, datetime.now(timezone.utc).isoformat()),
        )
        return {"status": "claimed"}


def _ledger_states(ledger: Path) -> dict[str, str]:
    """Return local task states without exposing manifest contents."""
    if not ledger.exists():
        return {}
    with closing(sqlite3.connect(ledger, timeout=10)) as db, db:
        _ensure_ledger(db)
        return dict(db.execute("SELECT task_id, status FROM tasks").fetchall())


def _read_executed_claim(ledger: Path, task_id: str) -> dict | None:
    """Read an existing local execution record without claiming a new task."""
    if not ledger.exists():
        return None
    with closing(sqlite3.connect(ledger, timeout=10)) as db, db:
        _ensure_ledger(db)
        row = db.execute(
            "SELECT task_digest, result_path, result_sha256 FROM tasks "
            "WHERE task_id=? AND status IN ('executed', 'publish_ready', 'publish_unknown')", (task_id,),
        ).fetchone()
    if row is None:
        return None
    return dict(zip(("task_digest", "result_path", "result_sha256"), row))


def _mark_task_executed(ledger: Path, task_id: str, result_path: Path,
                        result_sha256: str) -> None:
    if not result_path.is_absolute() or not re.fullmatch(r"[0-9a-f]{64}", result_sha256):
        raise TaskError("invalid executed result reference")
    with closing(sqlite3.connect(ledger, timeout=10)) as db, db:
        cursor = db.execute(
            "UPDATE tasks SET status='publish_ready', result_path=?, result_sha256=? "
            "WHERE task_id=? AND status='claimed'",
            (str(result_path), result_sha256, task_id),
        )
        if cursor.rowcount != 1:
            raise TaskError("task ledger state changed before execution record")


def _reserve_publication(ledger: Path, task_id: str) -> bool:
    with closing(sqlite3.connect(ledger, timeout=10)) as db, db:
        cursor = db.execute(
            "UPDATE tasks SET status='publish_unknown' WHERE task_id=? AND status='publish_ready'",
            (task_id,),
        )
        return cursor.rowcount == 1


def _mark_task_published(ledger: Path, task_id: str) -> None:
    with closing(sqlite3.connect(ledger, timeout=10)) as db, db:
        cursor = db.execute(
            "UPDATE tasks SET status='published' WHERE task_id=? "
            "AND status IN ('executed', 'publish_unknown', 'published')",
            (task_id,),
        )
        if cursor.rowcount != 1:
            raise TaskError("task ledger state changed before publication record")


def _complete_task(ledger: Path, task_id: str) -> None:
    """Legacy helper retained for the local one-shot runner tests."""
    with closing(sqlite3.connect(ledger, timeout=10)) as db, db:
        _ensure_ledger(db)
        db.execute("UPDATE tasks SET status='completed' WHERE task_id=?", (task_id,))


def _argv(task: dict, cli: str) -> list[str]:
    op, params = task["operation"], task["parameters"]
    if op == "eda.version":
        return [cli, "--version"]
    if op == "eda.doctor":
        return [cli, "doctor"]
    if op == "eda.invoke_help":
        return [cli, "invoke", "--help"]
    if op == "eda.functions_help":
        return [cli, "functions", "--help"]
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
    claimed = False
    try:
        task, task_digest = parse_task(raw)
        task_id = task["task_id"]
        if ledger is not None:
            claim = _claim_task(ledger, task_id, task_digest)
            if claim["status"] != "claimed":
                raise TaskError("task has a saved result; use the cloud publisher recovery path")
            claimed = True
        if not Path(cli).is_absolute() or not Path(cli).is_file():
            raise TaskError("configured CLI path unavailable")
        result = subprocess.run(_argv(task, cli), capture_output=True, text=True,
                                timeout=timeout, check=False, shell=False, cwd="/")
        stdout = result.stdout.encode("utf-8", errors="replace")
        stderr = result.stderr.encode("utf-8", errors="replace")
        if claimed:
            _complete_task(ledger, task_id)
        envelope = {
            "schema_version": "1", "task_id": task_id, "task_digest": task_digest,
            "requested_by_commit": task["requested_by_commit"],
            "operation": task["operation"], "started_at": started,
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "exit_code": result.returncode,
            "status": "success" if result.returncode == 0 else "command_failed",
            "stdout_sha256": _sha(stdout), "stderr_sha256": _sha(stderr),
            "stdout_redacted": _redact(result.stdout)[:16_000],
            "stderr_redacted": _redact(result.stderr)[:4_000],
        }
    except (TaskError, OSError, subprocess.TimeoutExpired, json.JSONDecodeError,
            sqlite3.Error) as exc:
        envelope = {
            "schema_version": "1", "task_id": task_id, "task_digest": task_digest,
            "started_at": started, "completed_at": datetime.now(timezone.utc).isoformat(),
            "status": "rejected_or_error", "exit_code": None,
            "error": _redact(str(exc))[:1000],
        }
    _atomic_json(outbox, envelope)
    return envelope
