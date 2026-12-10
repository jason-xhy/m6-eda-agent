"""Local SQLite task/session registry for daemon B. Stores metadata, not task payloads."""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from mac_orchestrator.task import OrchestratorTaskError

SESSION_REF = re.compile(r"^[A-Za-z0-9_.:-]{1,256}$")
STATUSES = {
    "accepted", "creating_session", "session_running",
    "waiting_for_auth", "waiting_for_quota",
    "completed", "failed", "cancelled", "rejected",
}
TRANSITIONS = {
    "accepted": {"creating_session", "cancelled", "rejected"},
    "creating_session": {"session_running", "waiting_for_auth", "waiting_for_quota", "failed", "cancelled"},
    "session_running": {"completed", "waiting_for_auth", "waiting_for_quota", "failed", "cancelled"},
    "waiting_for_auth": {"creating_session", "failed", "cancelled"},
    "waiting_for_quota": {"creating_session", "failed", "cancelled"},
    "completed": set(),
    "failed": set(),
    "cancelled": set(),
    "rejected": set(),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("""CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            manifest_sha256 TEXT NOT NULL,
            backend TEXT NOT NULL,
            status TEXT NOT NULL,
            session_ref TEXT,
            error_code TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""")
    except BaseException:
        db.close()
        raise
    return db


def claim_task(path: Path, *, task_id: str, manifest_sha256: str, backend: str) -> bool:
    """Atomically claim a task ID. Returns False for an exact replay; rejects ID reuse."""
    if not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{2,79}", task_id):
        raise OrchestratorTaskError("invalid task_id")
    if not isinstance(manifest_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", manifest_sha256):
        raise OrchestratorTaskError("invalid manifest digest")
    if not isinstance(backend, str) or backend != "chatgpt_ui":
        raise OrchestratorTaskError("only ChatGPT UI sessions are permitted; API backend is disabled")
    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT manifest_sha256, backend FROM tasks WHERE task_id=?", (task_id,)
        ).fetchone()
        if row:
            db.execute("ROLLBACK")
            if row != (manifest_sha256, backend):
                raise OrchestratorTaskError("task_id reused with different manifest")
            return False
        stamp = _now()
        db.execute(
            "INSERT INTO tasks(task_id, manifest_sha256, backend, status, created_at, updated_at) "
            "VALUES (?, ?, ?, 'accepted', ?, ?)",
            (task_id, manifest_sha256, backend, stamp, stamp),
        )
        db.execute("COMMIT")
        return True
    except Exception:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    finally:
        db.close()


def transition_task(path: Path, *, task_id: str, status: str,
                    session_ref: str | None = None, error_code: str | None = None) -> dict:
    if status not in STATUSES:
        raise OrchestratorTaskError("unknown task status")
    if session_ref is not None and (not isinstance(session_ref, str) or not SESSION_REF.fullmatch(session_ref)):
        raise OrchestratorTaskError("invalid session reference")
    if error_code is not None and (not isinstance(error_code, str) or len(error_code) > 80):
        raise OrchestratorTaskError("invalid error code")

    db = _connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT status, session_ref FROM tasks WHERE task_id=?", (task_id,)
        ).fetchone()
        if row is None:
            raise OrchestratorTaskError("unknown task_id")
        old_status, old_session = row
        if status not in TRANSITIONS[old_status]:
            raise OrchestratorTaskError(f"invalid task transition: {old_status} -> {status}")
        if old_session and session_ref and old_session != session_ref:
            raise OrchestratorTaskError("session reference cannot be replaced")
        effective_session = session_ref or old_session
        stamp = _now()
        db.execute(
            "UPDATE tasks SET status=?, session_ref=?, error_code=?, updated_at=? WHERE task_id=?",
            (status, effective_session, error_code, stamp, task_id),
        )
        result = db.execute(
            "SELECT task_id, manifest_sha256, backend, status, session_ref, error_code, created_at, updated_at "
            "FROM tasks WHERE task_id=?", (task_id,)
        ).fetchone()
        db.execute("COMMIT")
        keys = ("task_id", "manifest_sha256", "backend", "status", "session_ref",
                "error_code", "created_at", "updated_at")
        return dict(zip(keys, result))
    except Exception:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    finally:
        db.close()


def get_task(path: Path, task_id: str) -> dict | None:
    db = _connect(path)
    try:
        row = db.execute(
            "SELECT task_id, manifest_sha256, backend, status, session_ref, error_code, created_at, updated_at "
            "FROM tasks WHERE task_id=?", (task_id,)
        ).fetchone()
        if row is None:
            return None
        keys = ("task_id", "manifest_sha256", "backend", "status", "session_ref",
                "error_code", "created_at", "updated_at")
        return dict(zip(keys, row))
    finally:
        db.close()
