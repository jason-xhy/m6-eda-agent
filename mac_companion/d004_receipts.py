"""Private D004 admission and receipt ledger. Never persist argument or result bytes."""
import json
import os
import sqlite3
import stat
from contextlib import closing
from uuid import uuid4

from mac_orchestrator.receipt_scope import HEX, digest, validate_calls


def checked_path(path):
    info = path.parent.stat()
    if not path.is_absolute() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError("D004 ledger directory must be absolute, owned and private")
    if path.is_symlink():
        raise OSError("D004 database cannot be a symlink")
    if path.exists():
        info = path.stat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise OSError("invalid D004 database")
    return path


def _ensure_tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS d004_admissions (
        scope TEXT NOT NULL, call_id TEXT NOT NULL, tool TEXT NOT NULL,
        parameters_sha256 TEXT NOT NULL, admitted_at REAL NOT NULL,
        receipt TEXT, result_sha256 TEXT, PRIMARY KEY (scope, call_id))""")
    db.execute("""CREATE TABLE IF NOT EXISTS d004_seals (scope TEXT PRIMARY KEY)""")


def seal_scope(db, scope):
    _ensure_tables(db)
    db.execute("INSERT INTO d004_seals (scope) VALUES (?) ON CONFLICT DO NOTHING", (scope,))


def reserve_call(db, scope, tool, parameters, limit, stamp):
    _ensure_tables(db)
    if db.execute("SELECT 1 FROM d004_seals WHERE scope=?", (scope,)).fetchone():
        raise ValueError("D004 admission scope is sealed")
    count, = db.execute("SELECT COUNT(*) FROM d004_admissions WHERE scope=?", (scope,)).fetchone()
    if count >= limit:
        raise ValueError("D004 call limit reached")
    call = {"call_id_sha256": digest(str(uuid4())), "tool": tool,
            "parameters_sha256": digest(parameters)}
    db.execute("""INSERT INTO d004_admissions
                  (scope, call_id, tool, parameters_sha256, admitted_at) VALUES (?, ?, ?, ?, ?)""",
               (scope, call["call_id_sha256"], tool, call["parameters_sha256"], stamp))
    return call


def finish_call(path, scope, reservation, result):
    if result is None:
        status, code, output = "local_error", None, None
    elif reservation["tool"] == "companion.health":
        healthy = result["status"] == "healthy"
        status, code, output = ("success", 0, digest(result)) if healthy else (
            "local_error", None, digest(result))
    else:
        status, code, output = result["status"], result["exit_code"], result.get("stdout_sha256")
    call = dict(reservation, status=status, exit_code=code, stdout_sha256=output)
    validate_calls([call], {reservation["tool"]}, 1)
    receipt = {"schema_version": "1", "scope": scope, "call": call}
    result_sha256 = digest(result) if result is not None else None
    with closing(sqlite3.connect(checked_path(path).as_uri() + "?mode=rw", uri=True)) as db, db:
        cursor = db.execute("""UPDATE d004_admissions SET receipt=?, result_sha256=?
            WHERE scope=? AND call_id=? AND tool=? AND parameters_sha256=? AND receipt IS NULL""",
            (json.dumps(receipt, separators=(",", ":"), sort_keys=True),
             result_sha256, scope, reservation["call_id_sha256"], reservation["tool"],
             reservation["parameters_sha256"]))
        if cursor.rowcount != 1:
            raise OSError("D004 admission not found or already finalized")
    return receipt


def _read_scope(path, scope, *, require_seal):
    if not HEX.fullmatch(scope):
        raise ValueError("invalid D004 scope")
    if not path.exists():
        return None if require_seal else []
    with closing(sqlite3.connect(checked_path(path).as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        tables = {name for name, in db.execute(
            """SELECT name FROM sqlite_master WHERE type='table'
               AND name IN ('tasks', 'd004_admissions', 'd004_seals')""")}
        if "tasks" not in tables:
            raise OSError("D004 evidence requires the Supervisor ledger")
        if require_seal and ("d004_seals" not in tables or not db.execute(
                "SELECT 1 FROM d004_seals WHERE scope=?", (scope,)).fetchone()):
            return None
        if "d004_admissions" not in tables:
            if require_seal:
                raise OSError("D004 sealed scope has no admission ledger")
            return []
        rows = db.execute("""SELECT receipt, result_sha256 FROM d004_admissions
                            WHERE scope=? ORDER BY call_id LIMIT 501""", (scope,)).fetchall()
    if len(rows) > 500:
        raise OSError("D004 ledger exceeds the maximum call budget")
    if any(row[0] is None for row in rows):
        if require_seal:
            return None
        raise OSError("D004 admission has no durable outcome")
    return [(json.loads(receipt), result_sha256) for receipt, result_sha256 in rows]


def read_scope(path, scope):
    """Receipt-only historical view used by the existing proof format."""
    return [receipt for receipt, _ in _read_scope(path, scope, require_seal=False)]


def read_sealed_scope(path, scope):
    """Return terminal receipt/digest pairs, or None while open or draining."""
    return _read_scope(path, scope, require_seal=True)
