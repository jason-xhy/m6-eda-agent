"""A local export journal. The source adapter receives only a read request."""

from contextlib import closing
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
from typing import Protocol
import uuid

from .envelope import ID, InvalidEvent, Registration, canonical, decode, digest, matches, validate


class Unavailable(Exception):
    """The bounded source or journal failure category."""


@dataclass(frozen=True)
class Observation:
    key: str
    event_type: str
    occurred_at: str
    payload: dict
    task_id: str | None = None
    attempt: int | None = None
    candidate_commit: str | None = None
    evidence_refs: tuple[str, ...] = ()

    def projection(self):
        return {
            "event_type": self.event_type, "occurred_at": self.occurred_at,
            "payload": self.payload, "task_id": self.task_id, "attempt": self.attempt,
            "candidate_commit": self.candidate_commit, "evidence_refs": list(self.evidence_refs),
        }


@dataclass(frozen=True)
class Page:
    records: tuple[Observation, ...]
    cursor: str
    end: bool


class Source(Protocol):
    def validate_destination(self, destination: Path) -> None:
        """Reject a journal path within the protected source."""

    def read_page(self, scope: Registration, cursor: str | None, limit: int) -> Page | None:
        """Return a page, or None for a verified unobserved source."""


@dataclass(frozen=True)
class Result:
    status: str
    emitted: int = 0
    end: bool = True
    error: str | None = None


_SCHEMA = """
CREATE TABLE IF NOT EXISTS streams (
    stream TEXT PRIMARY KEY, binding BLOB NOT NULL, cursor TEXT, sequence INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS latest (
    stream TEXT NOT NULL, record_key TEXT NOT NULL, projection_digest TEXT NOT NULL,
    PRIMARY KEY (stream, record_key)
);
CREATE TABLE IF NOT EXISTS events (
    stream TEXT NOT NULL, sequence INTEGER NOT NULL, project TEXT NOT NULL,
    event_id TEXT NOT NULL UNIQUE, envelope BLOB NOT NULL, envelope_sha256 TEXT NOT NULL,
    PRIMARY KEY (stream, sequence)
);
"""
_SCOPED_CURSORS = """CREATE TABLE IF NOT EXISTS scoped_cursors (
    stream TEXT NOT NULL, project TEXT NOT NULL, cursor TEXT,
    PRIMARY KEY (stream, project)
)"""
_APPLICATION_ID = 0x46303036


def _journal_path(path, *, read_only=False):
    path = path.parent.resolve(strict=True) / path.name
    directory = path.parent.stat()
    if directory.st_uid != os.geteuid() or stat.S_IMODE(directory.st_mode) & 0o077:
        raise Unavailable("denied")
    if not read_only and not os.path.lexists(path):
        fd, name = tempfile.mkstemp(prefix=".f006-", dir=path.parent)
        os.close(fd)
        staging = Path(name)
        try:
            with closing(sqlite3.connect(staging)) as db:
                db.executescript(f"BEGIN; PRAGMA application_id={_APPLICATION_ID}; {_SCHEMA} COMMIT;")
            try:
                os.link(staging, path)
            except FileExistsError:
                pass
        finally:
            staging.unlink()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as original:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077):
            raise Unavailable("denied")
        header = original.read(100)
    if header[:16] != b"SQLite format 3\x00" or int.from_bytes(header[68:72], "big") != _APPLICATION_ID:
        raise Unavailable("denied")
    for suffix in ("-journal", "-wal", "-shm"):
        try:
            sidecar = path.with_name(path.name + suffix).lstat()
        except FileNotFoundError:
            continue
        if (not stat.S_ISREG(sidecar.st_mode) or sidecar.st_nlink != 1
                or sidecar.st_uid != os.geteuid()):
            raise Unavailable("denied")
    return path.as_uri() + ("?mode=ro" if read_only else "?mode=rw")


@dataclass(frozen=True)
class Original:
    sequence: int
    envelope: bytes
    sha256: str


@dataclass(frozen=True)
class RepairGrant:
    complete_stream: bool
    registered_scopes: frozenset[str]
    granted_scopes: frozenset[str]


class RepairAuthority(Protocol):
    def current_grant(self, principal: str, stream: str) -> RepairGrant | None:
        """Resolve the registered stream and principal grants from the trusted registry."""


@dataclass(frozen=True)
class CompleteStream:
    """Owner-injected registration for a shared sequence and separate project cursors."""

    stream: str
    device: str
    system: str
    projects: frozenset[str]

    def binding_for(self, registration):
        if (self.stream, self.device, self.system) != (
                registration.stream, registration.device, registration.system):
            raise Unavailable("denied")
        if (registration.project not in self.projects
                or not all(matches(ID, project) for project in self.projects)):
            raise Unavailable("denied")
        return canonical({"version": 2, "source": registration.source,
                          "device": self.device, "projects": sorted(self.projects)})


def read_originals(path: Path, authority: RepairAuthority, principal: str,
                   stream: str, first: int, last: int) -> tuple[Original, ...]:
    """Read a complete inclusive range from the owner's retained journal."""
    grant = authority.current_grant(principal, stream)
    if (grant is None or grant.complete_stream is not True or not grant.registered_scopes
            or not grant.registered_scopes <= grant.granted_scopes):
        raise Unavailable("denied")
    if (type(first) is not int or type(last) is not int
            or not 1 <= first <= last <= (1 << 63) - 1 or last - first >= 100):
        raise Unavailable("unsupported")
    try:
        with closing(sqlite3.connect(_journal_path(path, read_only=True),
                                     uri=True, timeout=1)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            binding = db.execute("SELECT binding FROM streams WHERE stream=?", (stream,)).fetchone()
            if binding is not None:
                try:
                    registration = decode(binding[0])
                except InvalidEvent:
                    raise Unavailable("corrupt") from None
                if not isinstance(registration, dict):
                    raise Unavailable("corrupt")
                if (registration.get("version") == 2
                        and registration.get("projects") != sorted(grant.registered_scopes)):
                    raise Unavailable("denied")
            rows = db.execute("""
                SELECT sequence, envelope, envelope_sha256, project FROM events
                WHERE stream=? AND sequence BETWEEN ? AND ? ORDER BY sequence
            """, (stream, first, last)).fetchall()
    except FileNotFoundError:
        raise Unavailable("missing") from None
    except (OSError, sqlite3.Error):
        raise Unavailable("corrupt") from None
    if len(rows) != last - first + 1:
        raise Unavailable("missing")
    originals = []
    for sequence, raw, expected, project in rows:
        if project not in grant.registered_scopes:
            raise Unavailable("denied")
        if not isinstance(raw, bytes) or digest(raw) != expected:
            raise Unavailable("conflict")
        try:
            envelope = decode(raw)
            if (not isinstance(envelope, dict) or canonical(envelope) != raw
                    or envelope.get("source_stream_id") != stream
                    or envelope.get("source_sequence") != sequence
                    or envelope.get("project_id") != project):
                raise Unavailable("conflict")
        except InvalidEvent:
            raise Unavailable("conflict") from None
        originals.append(Original(sequence, raw, expected))
    return tuple(originals)


def collect(path: Path, registration: Registration, source: Source, *,
            observed_at: str, limit: int = 100,
            complete_stream: CompleteStream | None = None) -> Result:
    """Collect one bounded page into a private, exporter-owned journal path."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid page limit")
    if not all(matches(ID, value) for value in
               (registration.stream, registration.project, registration.device)):
        raise ValueError("invalid registration")
    try:
        if complete_stream is None:
            binding = canonical({"source": registration.source, "project": registration.project})
        else:
            binding = complete_stream.binding_for(registration)
        source.validate_destination(path)
        with closing(sqlite3.connect(_journal_path(path), uri=True, timeout=1)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT binding, cursor, sequence FROM streams WHERE stream=?",
                             (registration.stream,)).fetchone()
            stored_binding, cursor, sequence = row or (binding, None, 0)
            if stored_binding != binding:
                raise Unavailable("conflict")
            if complete_stream is not None:
                db.execute(_SCOPED_CURSORS)
                scoped = db.execute("SELECT cursor FROM scoped_cursors WHERE stream=? AND project=?",
                                    (registration.stream, registration.project)).fetchone()
                cursor = None if scoped is None else scoped[0]
            page = source.read_page(registration, cursor, limit)
            if page is None:
                return Result("unobserved")
            if len(page.records) > limit:
                raise Unavailable("unsupported")
            initial = sequence
            for record in page.records:
                sequence = _append(db, registration, record, sequence, observed_at,
                                   scoped=complete_stream is not None)
            if complete_stream is not None:
                db.execute("""
                    INSERT INTO scoped_cursors VALUES (?, ?, ?)
                    ON CONFLICT(stream, project) DO UPDATE SET cursor=excluded.cursor
                """, (registration.stream, registration.project, page.cursor))
            db.execute("""
                INSERT INTO streams VALUES (?, ?, ?, ?)
                ON CONFLICT(stream) DO UPDATE SET cursor=excluded.cursor, sequence=excluded.sequence
            """, (registration.stream, binding, page.cursor if complete_stream is None else None,
                  sequence))
            return Result("available", sequence - initial, page.end)
    except Unavailable as exc:
        category = str(exc)
        if category not in {"missing", "busy", "denied", "corrupt", "unsupported", "conflict"}:
            category = "unsupported"
        return Result("unavailable", error=category)
    except InvalidEvent:
        return Result("unavailable", error="invalid_projection")
    except sqlite3.Error:
        return Result("unavailable", error="journal")
    except OSError:
        return Result("unavailable", error="journal")


def _append(db, registration, record, sequence, observed_at, *, scoped=False):
    projection = record.projection()
    projection_digest = digest(canonical(projection))
    candidate_sequence = sequence + 1
    event_id = "evt-" + uuid.uuid4().hex
    envelope = validate(canonical({
        **projection, "schema_version": "1", "visibility": "owner_private",
        "event_id": event_id, "source": registration.source,
        "source_stream_id": registration.stream, "source_sequence": candidate_sequence,
        "project_id": registration.project, "observed_at": observed_at,
        "payload_sha256": digest(canonical(record.payload)),
    }), registration)
    if not matches(ID, record.key):
        raise InvalidEvent("record_key")
    record_key = digest(canonical([registration.project, record.key])) if scoped else record.key
    previous = db.execute("SELECT projection_digest FROM latest WHERE stream=? AND record_key=?",
                          (registration.stream, record_key)).fetchone()
    if previous == (projection_digest,):
        return sequence
    db.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)", (
        registration.stream, candidate_sequence, registration.project,
        event_id, envelope, digest(envelope),
    ))
    db.execute("""
        INSERT INTO latest VALUES (?, ?, ?)
        ON CONFLICT(stream, record_key) DO UPDATE SET projection_digest=excluded.projection_digest
    """, (registration.stream, record_key, projection_digest))
    return candidate_sequence
