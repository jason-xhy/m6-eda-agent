"""Version 1 projections over the source owners' committed local data."""

from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from typing import Callable

from f006_export.envelope import ID, InvalidEvent, canonical, decode, digest, matches, number, shape, timestamp
from f006_export.journal import Observation, Page, Unavailable
from mac_companion.f006_supervisor_projection import (
    checkpoint_prefix, commit_identity, projection_checkpoint,
)


def _utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def opaque_source_id(system, native_id):
    """Return the public ID that the owner may authorize for a native record."""
    if matches(ID, native_id) and not native_id.startswith("old-"):
        return native_id
    return "old-" + digest(canonical([system, native_id]))[:60]


def _category(error):
    code = getattr(error, "sqlite_errorcode", 0) & 255
    if code in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
        return "busy"
    if code in {sqlite3.SQLITE_READONLY, sqlite3.SQLITE_PERM, sqlite3.SQLITE_AUTH}:
        return "denied"
    if code in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}:
        return "corrupt"
    return "unsupported"


def _readonly(path, *, confined):
    if not path.is_file():
        raise Unavailable("missing")
    candidates = (path.parent, path, Path(str(path) + "-wal"), Path(str(path) + "-shm"),
                  Path(str(path) + "-journal"))
    if not confined and any(candidate.exists() and os.access(candidate, os.W_OK)
                            for candidate in candidates):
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
    checkpoint: str | None = None
    stages_only: bool = False
    require_owner_commit: bool = False

    def validate_destination(self, destination):
        if destination.resolve().parent == self.path.resolve().parent:
            raise Unavailable("denied")

    def read_page(self, scope, cursor, limit):
        confined = sys.platform == "darwin"
        command = [sys.executable, "-B", "-E", "-s", "-m", "mac_companion._f006_sqlite_reader"]
        if confined:
            command = ["/usr/bin/sandbox-exec", "-p",
                       "(version 1)(allow default)(deny file-write*)", *command]
        registration = {key: sorted(value) if isinstance(value, frozenset) else value
                        for key, value in asdict(scope).items() if key != "evidence_allowed"}
        request = {**asdict(self), "path": str(self.path.absolute())}
        try:
            reply = subprocess.run(command, cwd=Path(__file__).resolve().parents[1],
                                   input=json.dumps([request, registration, cursor, limit]),
                                   capture_output=True, text=True, timeout=5, check=True)
            response = json.loads(reply.stdout)
        except subprocess.TimeoutExpired:
            raise Unavailable("busy") from None
        except (OSError, ValueError, subprocess.CalledProcessError):
            raise Unavailable("denied") from None
        if "error" in response:
            raise Unavailable(response["error"])
        return Page(tuple(Observation(**record) for record in response["records"]),
                    response["cursor"], response["end"])

    def _read_page(self, scope, cursor, limit, *, confined):
        if (scope.system, scope.project, scope.device, scope.stream) != (
                self.system, self.project, self.device, self.stream):
            raise Unavailable("denied")
        if self.system == "F002":
            query = """SELECT source.rowid, source.message_id, binding.project_id, status, updated_at
                       FROM deliveries AS source
                       LEFT JOIN delivery_projects AS binding ON binding.message_id=source.message_id"""
        elif self.system != "F003":
            raise Unavailable("unsupported")
        if self.stages_only and (self.system != "F003" or not matches(_HEX, self.checkpoint)):
            raise Unavailable("denied")
        try:
            path = self.path.resolve(strict=True)
            original = path.stat()
            identity = original.st_dev, original.st_ino
            cursor_scope = digest(canonical([self.system, self.project, self.device,
                                             self.stream, *identity]))
            if self.stages_only:
                cursor_scope = digest(canonical([cursor_scope, "stage-v1"]))
            previous = 0
            if cursor is not None:
                parts = cursor.split(":")
                if (len(parts) != 3 or parts[0] != cursor_scope or parts[1] not in ("end", "next")
                        or not re.fullmatch(r"[0-9]{1,19}", parts[2])
                        or int(parts[2]) > (1 << 63) - 1):
                    raise Unavailable("conflict")
                if parts[1] == "next" or self.stages_only:
                    previous = int(parts[2])
            with closing(_readonly(path, confined=confined)) as db:
                db.execute("BEGIN")
                if self.system == "F003":
                    owner_commit = commit_identity(db)
                    if ((owner_commit is None and self.require_owner_commit)
                            or (owner_commit is not None and self.checkpoint is None)):
                        raise Unavailable("denied")
                if self.checkpoint is not None:
                    if (self.system != "F003" or not matches(_HEX, self.checkpoint)
                            or projection_checkpoint(db) != self.checkpoint):
                        raise Unavailable("conflict")
                if self.system == "F003":
                    query = self._stage_query() if self.stages_only else self._supervisor_query(db)
                rows = db.execute(
                    f"{query} WHERE source.rowid > ? ORDER BY source.rowid LIMIT ?",
                    (previous, limit + 1),
                ).fetchall()
                records = tuple(record for row in rows[:limit]
                                if (record := self._project(scope, row[1:], row[0])) is not None)
                current = path.stat()
                if identity != (current.st_dev, current.st_ino) or path != self.path.resolve():
                    raise Unavailable("conflict")
        except sqlite3.Error as exc:
            raise Unavailable(_category(exc)) from None
        except PermissionError:
            raise Unavailable("denied") from None
        except FileNotFoundError:
            raise Unavailable("missing") from None
        except (ValueError, TypeError, OverflowError, OSError):
            raise Unavailable("corrupt") from None
        end = len(rows) <= limit
        # Preserve the terminal position, and start a fresh pass on the next call.
        last = rows[min(len(rows), limit) - 1][0] if rows else previous
        boundary = "end" if end else "next"
        return Page(records, f"{cursor_scope}:{boundary}:{last}", end)

    @staticmethod
    def _stage_query():
        return """SELECT source.rowid, task_id, project_id, attempt, candidate_commit,
                         occurred_at, previous_stage, stage FROM export_stages AS source"""

    @staticmethod
    def _supervisor_query(db):
        columns = """SELECT source.rowid, source.task_id, source.project_id,
                            source.status, source.attempt_count, source.updated_at"""
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type='table' AND name='iteration_submissions'").fetchone():
            return columns + """, submission.candidate_commit FROM tasks AS source
                LEFT JOIN iteration_submissions AS submission
                ON submission.task_id=source.task_id AND submission.attempt=source.attempt_count"""
        return columns + ", NULL FROM tasks AS source"

    def _project(self, scope, row, position):
        if self.stages_only:
            task, project, attempt, candidate, occurred_at, previous, stage = row
            task = opaque_source_id(self.system, task)
            if project != scope.project or task not in scope.task_ids:
                return None
            if previous not in scope.stages or stage not in scope.stages:
                raise Unavailable("denied")
            key = digest(canonical(["stage", position]))
            return Observation(key, "task.stage_changed", _utc(occurred_at),
                               {"previous_stage": previous, "stage": stage}, task_id=task,
                               attempt=attempt, candidate_commit=candidate)
        if self.system == "F003":
            task, project, state, attempt, updated, candidate = row
            task = opaque_source_id(self.system, task)
            if project != scope.project or task not in scope.task_ids:
                return None
            return Observation(task, "task.lifecycle_observed", _utc(updated),
                               {"state": state}, task_id=task, attempt=attempt,
                               candidate_commit=candidate)
        message, project, state, updated = row
        message = opaque_source_id(self.system, message)
        if project != scope.project or message not in scope.message_ids:
            return None
        return Observation(message, "delivery.state_observed", _utc(updated),
                           {"message_id": message, "state": state})


_HEX = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class F003Source:
    """Compose the owner projection with a current independent checkpoint."""

    source: SqliteSource
    current_checkpoint: Callable[[], str | None]
    authority_directory: Path | None = None

    @classmethod
    def bind(cls, source, anchor):
        """Select the guarded local entry point from an enrolled owner authority."""
        source = replace(source, path=source.path.resolve())
        source_directory = source.path.parent
        authority = anchor.directory.resolve()
        prefix = checkpoint_prefix(source.path)

        def current_checkpoint():
            value = anchor.current()
            if isinstance(value, str) and value.startswith(prefix):
                return value[len(prefix):]
            return None

        if (source.system != "F003" or source_directory.is_relative_to(authority)
                or authority.is_relative_to(source_directory)
                or not matches(_HEX, current_checkpoint())):
            raise Unavailable("denied")
        return cls(source, current_checkpoint, authority)

    def validate_destination(self, destination):
        self.source.validate_destination(destination)
        if (self.authority_directory is not None
                and destination.resolve().is_relative_to(self.authority_directory)):
            raise Unavailable("denied")

    def read_page(self, scope, cursor, limit):
        checkpoint = self.current_checkpoint()
        if self.source.system != "F003" or not matches(_HEX, checkpoint):
            raise Unavailable("denied")
        page = replace(self.source, checkpoint=checkpoint).read_page(scope, cursor, limit)
        if self.current_checkpoint() != checkpoint:
            raise Unavailable("conflict")
        return page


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
    members: frozenset[str] | None = None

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
            expected_manifest = dict(identity)
            if self.members is not None:
                if not scope.worker_ids <= self.members:
                    raise Unavailable("denied")
                expected_manifest["members"] = sorted(self.members)
            if (not shape(manifest, expected_manifest.keys() | {"scan"}) or not number(manifest["epoch"])
                    or any(manifest[key] != value for key, value in expected_manifest.items())):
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
            workers = snapshot["workers"]
            if not isinstance(workers, list):
                raise Unavailable("corrupt")
            filtered = []
            seen = set()
            for worker in workers:
                if not shape(worker, {"worker_id", "phase", "raw_freshness", "heartbeat_at"}):
                    raise Unavailable("corrupt")
                worker_id = worker["worker_id"]
                if (not matches(ID, worker_id) or worker_id in seen
                        or worker["phase"] not in ("polling", "idle", "degraded", "stopped",
                                                   "intake_complete", "unobserved")
                        or worker["raw_freshness"] not in ("recent", "stale", "unknown", "clock_anomaly")
                        or (worker["heartbeat_at"] is not None and not timestamp(worker["heartbeat_at"]))):
                    raise Unavailable("corrupt")
                seen.add(worker_id)
                if self.members is not None and worker_id not in self.members:
                    raise Unavailable("denied")
                if worker_id in scope.worker_ids:
                    filtered.append(worker)
            return {**snapshot, "workers": filtered}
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
            self._check_position(cursor, 0, "")
            return None
        records = []
        for worker in snapshot["workers"]:
            worker_id = worker["worker_id"]
            key = digest(canonical([self.device, self.session, snapshot["generation"], worker_id]))
            records.append(Observation(key, "worker.observed", snapshot["scan_at"], worker))
        records.sort(key=lambda record: record.key)
        if len(records) > limit or len({record.key for record in records}) != len(records):
            raise Unavailable("unsupported")
        generation = snapshot["generation"]
        fingerprint = digest(canonical([snapshot["scan_at"], [record.projection() for record in records]]))
        next_cursor = f"{self.session}:{self.epoch}:{generation}:{fingerprint}"
        self._check_position(cursor, generation, fingerprint)
        if cursor == next_cursor:
            return Page((), cursor, True)
        return Page(tuple(records), next_cursor, True)

    def _check_position(self, cursor, generation, fingerprint):
        if cursor is None:
            return
        parts = cursor.split(":")
        if len(parts) != 4 or any(not re.fullmatch(r"[0-9]{1,16}", part) for part in parts[1:3]):
            raise Unavailable("corrupt")
        session, epoch, previous, previous_fingerprint = parts
        if session != self.session:
            if self.members is None or self.epoch <= int(epoch):
                raise Unavailable("conflict")
            return
        if (self.epoch != int(epoch) or generation < int(previous)
                or (generation == int(previous) and fingerprint != previous_fingerprint)):
            raise Unavailable("conflict")
