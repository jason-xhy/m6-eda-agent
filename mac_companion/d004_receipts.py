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


def reserve_call(db, scope, tool, parameters, limit, stamp):
    db.execute("""CREATE TABLE IF NOT EXISTS d004_admissions (
        scope TEXT NOT NULL, call_id TEXT NOT NULL, tool TEXT NOT NULL,
        parameters_sha256 TEXT NOT NULL, admitted_at REAL NOT NULL,
        receipt TEXT, result_sha256 TEXT, PRIMARY KEY (scope, call_id))""")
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
            WHERE scope=? AND call_id=? AND receipt IS NULL""",
            (json.dumps(receipt, separators=(",", ":"), sort_keys=True),
             result_sha256, scope, reservation["call_id_sha256"]))
        if cursor.rowcount != 1:
            raise OSError("D004 admission not found or already finalized")
    return receipt


def read_scope(path, scope):
    if not HEX.fullmatch(scope):
        raise ValueError("invalid D004 scope")
    if not path.exists():
        return []
    with closing(sqlite3.connect(checked_path(path).as_uri() + "?mode=ro", uri=True)) as db:
        tables = {name for name, in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('tasks', 'd004_admissions')")}
        if "tasks" not in tables:
            raise OSError("D004 evidence requires the Supervisor ledger")
        if "d004_admissions" not in tables:
            return []
        rows = db.execute("SELECT receipt FROM d004_admissions WHERE scope=? LIMIT 501",
                          (scope,)).fetchall()
    if any(row[0] is None for row in rows):
        raise OSError("D004 admission has no durable outcome")
    return [json.loads(row[0]) for row in rows]
