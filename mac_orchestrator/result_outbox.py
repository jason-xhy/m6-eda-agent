"""Immutable local D004 evidence and a create-only private outbox interface."""
from __future__ import annotations

import hashlib
import os
import sqlite3
import stat
from contextlib import closing, nullcontext
from pathlib import Path
from typing import Callable, NamedTuple

from mac_orchestrator.result_policy import MAX_PROOF_BYTES, MAX_RESULT_BYTES, verify_result
from mac_orchestrator.task import TASK_ID


class OutboxError(ValueError):
    """Invalid evidence key, corrupt state, or a conflicting local result."""


class SavedResult(NamedTuple):
    digest: str
    wire: bytes
    proof: bytes | None


def result_path(task_id: str, attempt: int) -> str:
    if (not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id)
            or type(attempt) is not int or not 1 <= attempt <= 2**63 - 1):
        raise OutboxError("invalid result identity")
    return f"outbox/b/{task_id}/attempt-{attempt}.json"


def _read_row(db, key: str) -> SavedResult | None:
    row = db.execute("SELECT digest, wire FROM result_outbox WHERE key=?", (key,)).fetchone()
    if row is not None:
        digest, wire = row
        if (not isinstance(wire, bytes) or not 0 < len(wire) <= MAX_RESULT_BYTES
                or hashlib.sha256(wire).hexdigest() != digest):
            raise OutboxError("stored result bytes failed integrity verification")
        table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='result_policy_proof'")
        proof_row = (db.execute("SELECT proof FROM result_policy_proof WHERE key=?", (key,)).fetchone()
                     if table.fetchone() is not None else None)
        return SavedResult(digest, wire, proof_row[0] if proof_row is not None else None)
    return None


def _private_path(path: Path) -> None:
    parent = path.parent.stat()
    if parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) & 0o077:
        raise OutboxError("outbox directory must be private and locally owned")
    if path.is_symlink():
        raise OutboxError("outbox store cannot be a symlink")
    if path.exists():
        info = path.stat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077):
            raise OutboxError("invalid local outbox store")


def load_result(path: Path, *, task_id: str, attempt: int) -> SavedResult | None:
    key = result_path(task_id, attempt)
    if not path.exists() and not path.is_symlink():
        return None
    _private_path(path)
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        # Opening the file precedes the first transaction. An interrupted first
        # write may leave a private database with no committed schema.
        if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is None:
            return None
        return _read_row(db, key)


def store_result(path: Path, *, task_id: str, attempt: int, wire: bytes,
                 proof: bytes | None = None, write_fence=None) -> tuple[bool, str]:
    """Commit exact result and proof bytes together; never attach proof retroactively.

    A first proved write requires the caller's local eligibility fence, which
    stays held through commit. Historical unproved rows remain readable for
    rejection by collection and publication.
    """
    key = result_path(task_id, attempt)
    if not isinstance(wire, bytes) or not 0 < len(wire) <= MAX_RESULT_BYTES:
        raise OutboxError("invalid evidence bytes")
    if proof is not None and (not isinstance(proof, bytes) or not 0 < len(proof) <= MAX_PROOF_BYTES):
        raise OutboxError("invalid proof bytes")
    digest = hashlib.sha256(wire).hexdigest()
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    _private_path(path)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA synchronous=FULL")
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS result_outbox (
                      key TEXT PRIMARY KEY, digest TEXT NOT NULL, wire BLOB NOT NULL)""")
        row = _read_row(db, key)
        if row is not None:
            if row != SavedResult(digest, wire, proof):
                raise OutboxError("conflicting local result")
            return False, digest
        if proof is not None and write_fence is None:
            raise OutboxError("first proved write requires a running attempt fence")
        with (write_fence() if write_fence is not None else nullcontext()) as check_deadline, db:
            if write_fence is not None and not callable(check_deadline):
                raise OutboxError("attempt fence did not supply a deadline check")
            db.execute("INSERT INTO result_outbox VALUES (?, ?, ?)", (key, digest, wire))
            if proof is not None:
                db.execute("""CREATE TABLE IF NOT EXISTS result_policy_proof (
                              key TEXT PRIMARY KEY, proof BLOB NOT NULL)""")
                db.execute("INSERT INTO result_policy_proof VALUES (?, ?)", (key, proof))
            if check_deadline is not None:
                check_deadline()
    return True, digest


def publish_once(outbox: Path, *, task_id: str, attempt: int, enabled: bool = False,
                 verify_policy: Callable[[bytes], dict | None] | None = None,
                 read: Callable[[str], bytes | None] | None = None,
                 create: Callable[[str, bytes], None] | None = None) -> dict:
    """Publish saved evidence only. Read returns None solely for confirmed absence.

    The local verifier must authenticate the stored proof under current policy
    before either transport operation runs. Both native and equivalent
    results use the same exact-byte verifier on every publication attempt.
    The trusted transport is pinned to an authorized private repository/branch
    by the local caller. Create must be conditional on absence, including races.
    Transport I/O failures must raise OSError. The response from create alone
    never establishes success.
    """
    if enabled is not True:
        return {"schema_version": "1", "status": "disabled"}
    try:
        key = result_path(task_id, attempt)
        saved = load_result(outbox, task_id=task_id, attempt=attempt)
    except (OutboxError, OSError, sqlite3.Error):
        return {"schema_version": "1", "status": "blocked", "code": "LOCAL_OUTBOX_UNAVAILABLE"}
    if saved is None:
        return {"schema_version": "1", "status": "not_found"}
    digest, wire, proof = saved
    try:
        verify_result(wire, proof, task_id=task_id, attempt=attempt, verify=verify_policy)
    except (OSError, sqlite3.Error, TypeError, ValueError, KeyError, OverflowError, RecursionError):
        return {"schema_version": "1", "status": "blocked", "code": "RESULT_UNVERIFIED"}
    if not callable(read) or not callable(create):
        raise ValueError("explicit private outbox transport required")
    try:
        remote = read(key)
        if remote is None:
            try:
                create(key, wire)
            except OSError:
                # A timeout can follow a successful create. Read exact bytes.
                pass
            remote = read(key)
            success = "published"
        else:
            success = "already_published"
    except OSError:
        remote = None
    if remote is None:
        return {"schema_version": "1", "status": "retry", "code": "REMOTE_RESULT_UNCONFIRMED"}
    if not isinstance(remote, bytes) or remote != wire:
        return {"schema_version": "1", "status": "conflict", "code": "REMOTE_RESULT_DIFFERS"}
    return {"schema_version": "1", "status": success, "result_sha256": digest}
