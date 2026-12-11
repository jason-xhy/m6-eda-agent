"""Opt-in local MCP invocation receipts. Never persist arguments or tool output."""
import json
import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from mac_orchestrator.receipt_scope import HEX, digest


def checked_path(path):
    info = path.parent.stat()
    if not path.is_absolute() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError("D004 receipt directory must be absolute, owned and private")
    if path.is_symlink():
        raise OSError("D004 receipt database cannot be a symlink")
    if path.exists():
        info = path.stat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077 or info.st_nlink != 1):
            raise OSError("invalid D004 receipt database")
    return path


def record_call(scope, tool, parameters, run, *, environ=None, path=None):
    """Execute the existing read-only tool once and attach its new invocation receipt."""
    if scope is None:
        return run()
    if not isinstance(scope, str) or not HEX.fullmatch(scope):
        raise ValueError("invalid D004 scope")
    if path is None:
        setting = (os.environ if environ is None else environ).get("M6_D004_RECEIPTS_DB")
        if not setting:
            raise ValueError("D004 receipts are disabled")
        path = Path(setting)
    path = checked_path(path)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(path)) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS tool_receipts (
                      call_id TEXT PRIMARY KEY, scope TEXT NOT NULL, receipt TEXT NOT NULL)""")
        db.execute("CREATE INDEX IF NOT EXISTS tool_receipts_scope ON tool_receipts(scope)")
        call_id = digest(str(uuid4()))
        result = run()
        if tool == "companion.health":
            healthy = result["status"] == "healthy"
            status = "success" if healthy else "local_error"
            code = 0 if healthy else None
            output = digest(result)
        else:
            status, code, output = result["status"], result["exit_code"], result.get("stdout_sha256")
        receipt = {"schema_version": "1", "scope": scope, "call": {
            "call_id_sha256": call_id, "tool": tool, "parameters_sha256": digest(parameters),
            "status": status, "exit_code": code, "stdout_sha256": output,
        }}
        with db:
            db.execute("INSERT INTO tool_receipts VALUES (?, ?, ?)",
                       (call_id, scope, json.dumps(receipt, separators=(",", ":"), sort_keys=True)))
    return {**result, "d004_receipt": receipt}


def read_scope(path, scope):
    if not path.exists():
        return []
    if not HEX.fullmatch(scope):
        raise ValueError("invalid D004 scope")
    with closing(sqlite3.connect(checked_path(path).as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT receipt FROM tool_receipts WHERE scope=? LIMIT 501",
                          (scope,)).fetchall()
    return [json.loads(row[0]) for row in rows]
