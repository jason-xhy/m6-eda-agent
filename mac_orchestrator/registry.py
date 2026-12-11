"""B-owned session metadata registry; F003 remains the sole task-state authority."""
from __future__ import annotations

import re
import sqlite3
import stat
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from mac_orchestrator.result_contract import DIGEST, SESSION_REF
from mac_orchestrator.task import OrchestratorTaskError

TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,79}$")
BACKENDS = {"chatgpt_ui"}
SESSION_STATES = {
    "registered", "creating", "created", "bound", "unknown",
    "blocked", "closed", "cancelled",
}
TRANSITIONS = {
    "registered": {"creating", "blocked", "cancelled"},
    "creating": {"created", "unknown", "blocked", "cancelled"},
    "created": {"bound", "unknown", "closed"},
    "bound": {"unknown", "closed"},
    # Unknown is an ambiguity fence. It can only move after explicit reconciliation.
    "unknown": {"created", "bound", "closed", "blocked"},
    "blocked": {"creating", "cancelled"},
    "closed": set(),
    "cancelled": set(),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect(path: Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    parent = path.parent.stat()
    if stat.S_IMODE(parent.st_mode) & 0o077:
        raise OrchestratorTaskError("session registry directory must be private (0700)")
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    try:
        path.chmod(0o600)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("""CREATE TABLE IF NOT EXISTS sessions (
            task_id TEXT PRIMARY KEY,
            manifest_sha256 TEXT NOT NULL,
            backend TEXT NOT NULL,
            session_state TEXT NOT NULL,
            session_ref TEXT,
            error_code TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""")
    except BaseException:
        db.close()
        raise
    return db


def claim_session(path: Path, *, task_id: str, manifest_sha256: str,
                  backend: str = "chatgpt_ui") -> bool:
    """Register one task/session relationship; exact replays are no-ops."""
    if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
        raise OrchestratorTaskError("invalid task_id")
    if not isinstance(manifest_sha256, str) or not DIGEST.fullmatch(manifest_sha256):
        raise OrchestratorTaskError("invalid manifest digest")
    if not isinstance(backend, str) or backend not in BACKENDS:
        raise OrchestratorTaskError("only ChatGPT UI sessions are permitted; API backend is disabled")

    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT manifest_sha256, backend FROM sessions WHERE task_id=?", (task_id,)
        ).fetchone()
        if row:
            db.execute("ROLLBACK")
            if row != (manifest_sha256, backend):
                raise OrchestratorTaskError("task_id reused with different session manifest")
            return False
        stamp = _now()
        db.execute(
            """INSERT INTO sessions(task_id, manifest_sha256, backend, session_state,
               created_at, updated_at) VALUES (?, ?, ?, 'registered', ?, ?)""",
            (task_id, manifest_sha256, backend, stamp, stamp),
        )
        db.execute("COMMIT")
        return True


def transition_session(path: Path, *, task_id: str, session_state: str,
                       session_ref: str | None = None,
                       error_code: str | None = None,
                       reconciliation_confirmed: bool = False) -> dict:
    """Change only B's session lifecycle, never the F003 task lifecycle."""
    if session_state not in SESSION_STATES:
        raise OrchestratorTaskError("unknown session state")
    if session_ref is not None and (
        not isinstance(session_ref, str) or not SESSION_REF.fullmatch(session_ref)
    ):
        raise OrchestratorTaskError("invalid session reference")
    if error_code is not None and (
        not isinstance(error_code, str) or not re.fullmatch(r"[A-Z0-9_]{1,80}", error_code)
    ):
        raise OrchestratorTaskError("invalid stable error code")
    if type(reconciliation_confirmed) is not bool:
        raise OrchestratorTaskError("reconciliation_confirmed must be boolean")

    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT session_state, session_ref FROM sessions WHERE task_id=?", (task_id,)
        ).fetchone()
        if row is None:
            raise OrchestratorTaskError("unknown task session")
        old_state, old_ref = row
        if session_state not in TRANSITIONS[old_state]:
            raise OrchestratorTaskError(f"invalid session transition: {old_state} -> {session_state}")
        if old_state == "unknown" and not reconciliation_confirmed:
            raise OrchestratorTaskError("unknown session requires explicit reconciliation")
        if old_ref and session_ref and old_ref != session_ref:
            raise OrchestratorTaskError("session reference cannot be replaced")
        effective_ref = session_ref or old_ref
        if session_state in {"created", "bound"} and not effective_ref:
            raise OrchestratorTaskError("created/bound session requires a session reference")
        stamp = _now()
        db.execute(
            """UPDATE sessions SET session_state=?, session_ref=?, error_code=?, updated_at=?
               WHERE task_id=?""",
            (session_state, effective_ref, error_code, stamp, task_id),
        )
        result = db.execute(
            """SELECT task_id, manifest_sha256, backend, session_state, session_ref,
               error_code, created_at, updated_at FROM sessions WHERE task_id=?""",
            (task_id,),
        ).fetchone()
        db.execute("COMMIT")
    keys = ("task_id", "manifest_sha256", "backend", "session_state",
            "session_ref", "error_code", "created_at", "updated_at")
    return dict(zip(keys, result))


def get_session(path: Path, task_id: str) -> dict | None:
    with closing(_connect(path)) as db:
        row = db.execute(
            """SELECT task_id, manifest_sha256, backend, session_state, session_ref,
               error_code, created_at, updated_at FROM sessions WHERE task_id=?""",
            (task_id,),
        ).fetchone()
    if row is None:
        return None
    keys = ("task_id", "manifest_sha256", "backend", "session_state",
            "session_ref", "error_code", "created_at", "updated_at")
    return dict(zip(keys, row))


@contextmanager
def fence_bound_session(path: Path, *, task_id: str, manifest_sha256: str, session_ref: str):
    """Keep the matching Chat binding eligible through the caller's local commit.

    The caller holds the destination write transaction and finishes it before
    exiting this fence. This transaction never updates the session.
    """
    with closing(_connect(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute(
            """SELECT manifest_sha256, session_ref FROM sessions WHERE task_id=?
               AND backend='chatgpt_ui' AND session_state='bound'""",
            (task_id,),
        ).fetchone()
        if current != (manifest_sha256, session_ref):
            raise OrchestratorTaskError("bound Chat session changed before local commit")
        yield
