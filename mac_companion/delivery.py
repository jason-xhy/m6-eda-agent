"""Durable, idempotent delivery queue for cloud and ChatGPT UI messages.

The queue never assumes exactly-once delivery. A sender must distinguish a
definite rejection from an ambiguous outcome (timeout/disconnect after send).
Ambiguous sends are quarantined as 'unknown' and are never retried automatically.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import stat
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_MESSAGE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{2,127}$")
_TRANSPORT = re.compile(r"^[a-z][a-z0-9_.-]{1,31}$")
_ERROR_CODE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
_RECEIPT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,255}$")


class DeliveryError(ValueError):
    pass


def _now(value: float | None = None) -> float:
    if value is None:
        return datetime.now(timezone.utc).timestamp()
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise DeliveryError("timestamp must be finite and nonnegative")
    return float(value)


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory_mode = stat.S_IMODE(path.parent.stat().st_mode)
    if directory_mode & 0o077:
        raise DeliveryError("delivery state directory must be private (0700)")
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    try:
        path.chmod(0o600)
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("""CREATE TABLE IF NOT EXISTS deliveries (
            message_id TEXT PRIMARY KEY,
            transport TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            payload_sha256 TEXT NOT NULL,
            status TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            next_attempt_at REAL NOT NULL,
            lease_until REAL,
            receipt TEXT,
            last_error_code TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )""")
        db.execute("""CREATE TABLE IF NOT EXISTS delivery_projects (
            message_id TEXT PRIMARY KEY REFERENCES deliveries(message_id),
            project_id TEXT NOT NULL
        )""")
    except BaseException:
        db.close()
        raise
    return db


def enqueue(path: Path, *, message_id: str, transport: str,
            payload: dict[str, Any], now: float | None = None,
            project_id: str | None = None) -> bool:
    """Persist a message before sending. Exact duplicate enqueue is idempotent."""
    if not isinstance(message_id, str) or not _MESSAGE_ID.fullmatch(message_id):
        raise DeliveryError("invalid message_id")
    if not isinstance(transport, str) or not _TRANSPORT.fullmatch(transport):
        raise DeliveryError("invalid transport")
    if project_id is not None and (not isinstance(project_id, str)
                                   or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", project_id)):
        raise DeliveryError("invalid project_id")
    if not isinstance(payload, dict):
        raise DeliveryError("payload must be an object")
    try:
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise DeliveryError("payload is not canonical JSON data") from exc
    raw = encoded.encode("utf-8")
    if not raw or len(raw) > 65_536:
        raise DeliveryError("payload size invalid")
    digest = hashlib.sha256(raw).hexdigest()
    stamp = _now(now)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT transport, payload_sha256 FROM deliveries WHERE message_id=?",
            (message_id,),
        ).fetchone()
        if row:
            if row != (transport, digest):
                raise DeliveryError("message_id reused with different content")
            if project_id is not None:
                binding = db.execute("SELECT project_id FROM delivery_projects WHERE message_id=?",
                                     (message_id,)).fetchone()
                if binding is not None and binding != (project_id,):
                    raise DeliveryError("message_id bound to a different project")
            return False
        db.execute(
            """INSERT INTO deliveries
            (message_id, transport, payload_json, payload_sha256, status,
             attempts, next_attempt_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'pending', 0, ?, ?, ?)""",
            (message_id, transport, encoded, digest, stamp, stamp, stamp),
        )
        if project_id is not None:
            db.execute("INSERT INTO delivery_projects VALUES (?, ?)", (message_id, project_id))
        return True


def record_pending_reason(path: Path, *, message_id: str, transport: str,
                          expected_payload_sha256: str, reason: str, now: float) -> bool:
    """Record an availability observation on an exact, unclaimed delivery."""
    if not isinstance(reason, str) or not _ERROR_CODE.fullmatch(reason):
        raise DeliveryError("invalid pending reason")
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        updated = db.execute(
            """UPDATE deliveries SET last_error_code=?, updated_at=?
               WHERE message_id=? AND transport=? AND payload_sha256=?
               AND status='pending' AND attempts=0""",
            (reason, _now(now), message_id, transport, expected_payload_sha256),
        )
        return updated.rowcount == 1


def claim_next(path: Path, *, transport: str, now: float | None = None,
               lease_seconds: int = 60, target_message_id: str | None = None,
               expected_payload_sha256: str | None = None) -> dict | None:
    """Atomically claim a due message and return its monotonic fencing attempt.

    A targeted claim must match both message ID and payload digest; it never
    falls back to another message.

    Watchdog recovery quarantines expired sending rows; claiming never replays them.
    """
    if not isinstance(transport, str) or not _TRANSPORT.fullmatch(transport):
        raise DeliveryError("invalid transport")
    if type(lease_seconds) is not int or not 5 <= lease_seconds <= 3600:
        raise DeliveryError("lease_seconds out of range")
    targeted = target_message_id is not None
    if targeted:
        if (not isinstance(target_message_id, str) or not _MESSAGE_ID.fullmatch(target_message_id)
                or not isinstance(expected_payload_sha256, str)
                or not re.fullmatch(r"[0-9a-f]{64}", expected_payload_sha256)):
            raise DeliveryError("invalid targeted claim")
    elif expected_payload_sha256 is not None:
        raise DeliveryError("targeted claim requires message identity")
    stamp = _now(now)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if targeted:
            row = db.execute(
                """SELECT message_id, payload_json, payload_sha256, attempts
                   FROM deliveries WHERE transport=? AND status IN ('pending','retry_wait')
                   AND next_attempt_at<=? AND message_id=? AND payload_sha256=?""",
                (transport, stamp, target_message_id, expected_payload_sha256),
            ).fetchone()
        else:
            row = db.execute(
                """SELECT message_id, payload_json, payload_sha256, attempts
                   FROM deliveries
                   WHERE transport=? AND status IN ('pending','retry_wait')
                     AND next_attempt_at<=?
                   ORDER BY created_at, message_id LIMIT 1""",
                (transport, stamp),
            ).fetchone()
        if row is None:
            return None
        message_id, payload_json, digest, attempts = row
        if hashlib.sha256(payload_json.encode("utf-8")).hexdigest() != digest:
            db.execute(
                "UPDATE deliveries SET status='failed', last_error_code='PAYLOAD_HASH_MISMATCH', updated_at=? WHERE message_id=?",
                (stamp, message_id),
            )
            db.execute("COMMIT")
            raise DeliveryError("stored payload digest mismatch")
        cursor = db.execute(
            """UPDATE deliveries SET status='sending', attempts=attempts+1,
               lease_until=?, updated_at=? WHERE message_id=?
               AND status IN ('pending','retry_wait')""",
            (stamp + lease_seconds, stamp, message_id),
        )
        if cursor.rowcount != 1:
            return None
        return {
            "message_id": message_id,
            "transport": transport,
            "payload": json.loads(payload_json),
            "payload_sha256": digest,
            "attempt": attempts + 1,
            "lease_until": stamp + lease_seconds,
        }


def _validate_attempt(attempt: int) -> None:
    if type(attempt) is not int or not 1 <= attempt < 2**63:
        raise DeliveryError("invalid delivery attempt")


def _active_attempt(current: int, expected: int, lease_until: float | None,
                    stamp: float) -> None:
    if current != expected:
        raise DeliveryError("stale delivery attempt")
    if lease_until is None or lease_until <= stamp:
        raise DeliveryError("delivery lease expired; reconcile before changing state")


def acknowledge(path: Path, *, message_id: str, attempt: int, receipt: str,
                now: float | None = None) -> None:
    """Record a receipt for the current unexpired send; exact ACK replay is safe."""
    _validate_attempt(attempt)
    if not isinstance(receipt, str) or not _RECEIPT.fullmatch(receipt):
        raise DeliveryError("invalid delivery receipt")
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        stamp = _now(now)
        row = db.execute(
            "SELECT status, receipt, attempts, lease_until FROM deliveries WHERE message_id=?", (message_id,)
        ).fetchone()
        if row is None:
            raise DeliveryError("unknown message_id")
        status, old_receipt, current, lease_until = row
        if current != attempt:
            raise DeliveryError("stale delivery attempt")
        if status == "delivered":
            if old_receipt != receipt:
                raise DeliveryError("conflicting delivery receipt")
            return
        if status != "sending":
            raise DeliveryError("message is not awaiting acknowledgement")
        _active_attempt(current, attempt, lease_until, stamp)
        db.execute(
            """UPDATE deliveries SET status='delivered', receipt=?, lease_until=NULL,
               last_error_code=NULL, updated_at=? WHERE message_id=?""",
            (receipt, stamp, message_id),
        )


def retry_definite_failure(path: Path, *, message_id: str, attempt: int, error_code: str,
                           now: float | None = None, max_attempts: int = 5,
                           base_delay: int = 2, max_delay: int = 300) -> float | None:
    """Retry only the current unexpired send after proven non-acceptance."""
    _validate_attempt(attempt)
    if not isinstance(error_code, str) or not _ERROR_CODE.fullmatch(error_code):
        raise DeliveryError("invalid error_code")
    if type(max_attempts) is not int or not 1 <= max_attempts <= 20:
        raise DeliveryError("max_attempts out of range")
    if type(base_delay) is not int or not 1 <= base_delay <= 3600:
        raise DeliveryError("base_delay out of range")
    if type(max_delay) is not int or not base_delay <= max_delay <= 86_400:
        raise DeliveryError("max_delay out of range")
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        stamp = _now(now)
        row = db.execute(
            "SELECT status, attempts, lease_until FROM deliveries WHERE message_id=?", (message_id,)
        ).fetchone()
        if row is None:
            raise DeliveryError("unknown message_id")
        status, attempts, lease_until = row
        if status != "sending":
            raise DeliveryError("only a sending message can be retried")
        _active_attempt(attempts, attempt, lease_until, stamp)
        if attempts >= max_attempts:
            db.execute(
                """UPDATE deliveries SET status='failed', last_error_code=?,
                   lease_until=NULL, updated_at=? WHERE message_id=?""",
                (error_code, stamp, message_id),
            )
            return None
        delay = min(base_delay * (2 ** max(0, attempts - 1)), max_delay)
        due = stamp + delay
        db.execute(
            """UPDATE deliveries SET status='retry_wait', next_attempt_at=?,
               lease_until=NULL, last_error_code=?, updated_at=? WHERE message_id=?""",
            (due, error_code, stamp, message_id),
        )
        return due


def mark_ambiguous(path: Path, *, message_id: str, attempt: int, error_code: str = "ACK_UNKNOWN",
                   now: float | None = None) -> None:
    """Quarantine only the current unexpired send; never automatically replay."""
    _validate_attempt(attempt)
    if not isinstance(error_code, str) or not _ERROR_CODE.fullmatch(error_code):
        raise DeliveryError("invalid error_code")
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        stamp = _now(now)
        cursor = db.execute(
            """UPDATE deliveries SET status='unknown', last_error_code=?,
               lease_until=NULL, updated_at=? WHERE message_id=? AND status='sending'
               AND attempts=? AND lease_until>?""",
            (error_code, stamp, message_id, attempt, stamp),
        )
        if cursor.rowcount != 1:
            raise DeliveryError("message is not in sending state for this active attempt")


def recover_expired_sends(path: Path, *, now: float | None = None) -> list[str]:
    """Convert expired in-flight sends to unknown, never to pending."""
    stamp = _now(now)
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(
            "SELECT message_id FROM deliveries WHERE status='sending' AND lease_until<=?",
            (stamp,),
        ).fetchall()
        ids = [row[0] for row in rows]
        db.execute(
            """UPDATE deliveries SET status='unknown', last_error_code='LEASE_EXPIRED',
               lease_until=NULL, updated_at=? WHERE status='sending' AND lease_until<=?""",
            (stamp, stamp),
        )
        return ids


def resolve_unknown(path: Path, *, message_id: str, attempt: int, delivered: bool,
                    receipt: str | None = None, now: float | None = None) -> None:
    """Resolve the specific ambiguous attempt after external/UI reconciliation."""
    _validate_attempt(attempt)
    if type(delivered) is not bool:
        raise DeliveryError("delivered must be boolean")
    stamp = _now(now)
    if delivered:
        if not isinstance(receipt, str) or not _RECEIPT.fullmatch(receipt):
            raise DeliveryError("a verified receipt is required")
        new_status, next_at = "delivered", stamp
    else:
        if receipt is not None:
            raise DeliveryError("receipt must be absent when delivery is disproved")
        new_status, next_at = "pending", stamp
    with closing(_connect(path)) as db, db:
        cursor = db.execute(
            """UPDATE deliveries SET status=?, receipt=?, next_attempt_at=?,
               last_error_code=NULL, updated_at=? WHERE message_id=? AND status='unknown'
               AND attempts=?""",
            (new_status, receipt if delivered else None, next_at, stamp, message_id, attempt),
        )
        if cursor.rowcount != 1:
            raise DeliveryError("message is not in unknown state for this attempt")


def get_delivery(path: Path, message_id: str) -> dict | None:
    with closing(_connect(path)) as db:
        row = db.execute(
            """SELECT message_id, transport, payload_sha256, status, attempts,
               next_attempt_at, lease_until, receipt, last_error_code
               FROM deliveries WHERE message_id=?""",
            (message_id,),
        ).fetchone()
    if row is None:
        return None
    keys = ("message_id", "transport", "payload_sha256", "status", "attempts",
            "next_attempt_at", "lease_until", "receipt", "last_error_code")
    return dict(zip(keys, row))


def delivery_summary(path: Path) -> dict:
    """Return only counts, never message contents or conversation references."""
    with closing(_connect(path)) as db:
        counts = dict(db.execute("SELECT status, count(*) FROM deliveries GROUP BY status"))
    return {status: counts.get(status, 0) for status in
            ("pending", "sending", "retry_wait", "delivered", "failed", "unknown")}
