"""Version 1 projections over the source owners' committed local data."""

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sqlite3
from typing import Callable

from f006_export.envelope import ID, InvalidEvent, canonical, decode, digest, matches, number, shape, timestamp
from f006_export.journal import Observation, Page, Unavailable


def _utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _category(error):
    code = getattr(error, "sqlite_errorcode", 0) & 255
    if code in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
        return "busy"
    if code in {sqlite3.SQLITE_READONLY, sqlite3.SQLITE_PERM, sqlite3.SQLITE_AUTH}:
        return "denied"
    if code in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}:
        return "corrupt"
    return "unsupported"


def _readonly(path):
    # A readonly SQLite connection may still create or update WAL sidecars.
    # The source owner's permissions must also deny those filesystem writes.
    if not path.is_file():
        raise Unavailable("missing")
    candidates = (path.parent, path, Path(str(path) + "-wal"), Path(str(path) + "-shm"),
                  Path(str(path) + "-journal"))
    if any(candidate.exists() and os.access(candidate, os.W_OK) for candidate in candidates):
        raise Unavailable("denied")
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0)
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        return db
    except sqlite3.Error:
        db.close()
        raise


@dataclass(frozen=True)
class SqliteSource:
    path: Path
    system: str
    project: str
    device: str
    stream: str

    def validate_destination(self, destination):
        if destination.resolve().parent == self.path.resolve().parent:
            raise Unavailable("denied")

    def read_page(self, scope, cursor, limit):
        if (scope.system, scope.project, scope.device, scope.stream) != (
                self.system, self.project, self.device, self.stream):
            raise Unavailable("denied")
        if self.system == "F003":
            query = "SELECT rowid, task_id, project_id, status, attempt_count, updated_at FROM tasks"
        elif self.system == "F002":
            query = "SELECT rowid, message_id, status, updated_at FROM deliveries"
        else:
            raise Unavailable("unsupported")
        cursor_scope = digest(canonical([self.system, self.project, self.device, self.stream]))
        if cursor is None:
            previous = 0
        else:
            scope_digest, _, position = cursor.partition(":")
            if scope_digest != cursor_scope or not re.fullmatch(r"[0-9]{1,19}", position):
                raise Unavailable("denied")
            previous = int(position)
        try:
            with closing(_readonly(self.path.resolve())) as db:
                db.execute("BEGIN")
                rows = db.execute(
                    f"{query} WHERE rowid > ? ORDER BY rowid LIMIT ?",
                    (previous, limit + 1),
                ).fetchall()
                records = tuple(record for row in rows[:limit]
                                if (record := self._project(scope, row[1:])) is not None)
        except sqlite3.Error as exc:
            raise Unavailable(_category(exc)) from None
        except PermissionError:
            raise Unavailable("denied") from None
        except (ValueError, TypeError, OverflowError, OSError):
            raise Unavailable("corrupt") from None
        end = len(rows) <= limit
        # A new pass is required to see subsequent mutations of earlier rows.
        next_key = 0 if end else rows[limit - 1][0]
        return Page(records, f"{cursor_scope}:{next_key}", end)

    def _project(self, scope, row):
        if self.system == "F003":
            task, project, state, attempt, updated = row
            if project != scope.project or task not in scope.task_ids:
                return None
            return Observation(task, "task.lifecycle_observed", _utc(updated),
                               {"state": state}, task_id=task, attempt=attempt)
        message, state, updated = row
        if message not in scope.message_ids:
            return None
        return Observation(message, "delivery.state_observed", _utc(updated),
                           {"message_id": message, "state": state})


_HEX = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class WatchdogSource:
    directory: Path
    device: str
    stream: str
    project: str
    session: str
    epoch: int
    publisher: str
    verify_manifest: Callable[[bytes], bool]

    def validate_destination(self, destination):
        if destination.resolve().is_relative_to(self.directory.resolve()):
            raise Unavailable("denied")

    def read_snapshot(self, scope):
        if (scope.system, scope.device, scope.stream, scope.project) != (
                "Watchdog", self.device, self.stream, self.project):
            raise Unavailable("denied")
        try:
            raw = self._read("manifest.json")
            if not self.verify_manifest(raw):
                raise Unavailable("denied")
            manifest = decode(raw)
            identity = {"device": self.device, "stream": self.stream, "project": self.project,
                        "session": self.session, "epoch": self.epoch, "version": "2",
                        "publisher": self.publisher}
            if (not shape(manifest, identity.keys() | {"scan"}) or not number(manifest["epoch"])
                    or any(manifest[key] != value for key, value in identity.items())):
                raise Unavailable("conflict")
            scan = manifest["scan"]
            if scan is None:
                return None
            if (not shape(scan, {"generation", "sha256"}) or not number(scan["generation"])
                    or not matches(_HEX, scan["sha256"])):
                raise Unavailable("corrupt")
            snapshot_raw = self._read(scan["sha256"] + ".json")
            if digest(snapshot_raw) != scan["sha256"]:
                raise Unavailable("corrupt")
            snapshot = decode(snapshot_raw)
            expected = {**identity, "generation": scan["generation"]}
            if (not shape(snapshot, expected.keys() | {"scan_at", "workers"})
                    or not number(snapshot["epoch"]) or not number(snapshot["generation"])
                    or not timestamp(snapshot["scan_at"])
                    or any(snapshot[key] != value for key, value in expected.items())):
                raise Unavailable("conflict")
            return snapshot
        except FileNotFoundError:
            raise Unavailable("missing") from None
        except PermissionError:
            raise Unavailable("denied") from None
        except (OSError, InvalidEvent):
            raise Unavailable("corrupt") from None

    def _read(self, name):
        with (self.directory / name).open("rb") as source:
            return source.read(16385)

    def read_page(self, scope, cursor, limit):
        snapshot = self.read_snapshot(scope)
        if snapshot is None:
            if cursor is not None:
                raise Unavailable("conflict")
            return None
        workers = snapshot["workers"]
        if not isinstance(workers, list):
            raise Unavailable("corrupt")
        records = []
        for worker in workers:
            if not shape(worker, {"worker_id", "phase", "raw_freshness", "heartbeat_at"}):
                raise Unavailable("corrupt")
            worker_id = worker["worker_id"]
            if not matches(ID, worker_id):
                raise Unavailable("corrupt")
            if worker_id in scope.worker_ids:
                key = digest(canonical([self.session, snapshot["generation"], worker_id]))
                records.append(Observation(key, "worker.observed", snapshot["scan_at"], worker))
        records.sort(key=lambda record: record.key)
        if len(records) > limit or len({record.key for record in records}) != len(records):
            raise Unavailable("unsupported")
        generation = snapshot["generation"]
        fingerprint = digest(canonical([snapshot["scan_at"], [record.projection() for record in records]]))
        next_cursor = f"{self.session}:{self.epoch}:{generation}:{fingerprint}"
        if cursor is not None:
            parts = cursor.split(":")
            if len(parts) != 4 or not re.fullmatch(r"[0-9]{1,16}", parts[2]):
                raise Unavailable("corrupt")
            session, epoch, previous, previous_fingerprint = parts
            if (session != self.session or epoch != str(self.epoch) or generation < int(previous)
                    or (generation == int(previous) and fingerprint != previous_fingerprint)):
                raise Unavailable("conflict")
            if cursor == next_cursor:
                return Page((), cursor, True)
        return Page(tuple(records), next_cursor, True)
