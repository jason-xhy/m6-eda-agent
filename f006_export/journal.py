"""A local export journal. The source adapter receives only a read request."""

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
import sqlite3
import stat
from typing import Protocol
import uuid

from .envelope import ID, InvalidEvent, Registration, canonical, digest, matches, validate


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


def collect(path: Path, registration: Registration, source: Source, *,
            observed_at: str, limit: int = 100) -> Result:
    """Collect one bounded page into a private, exporter-owned journal path."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid page limit")
    if not all(matches(ID, value) for value in
               (registration.stream, registration.project, registration.device)):
        raise ValueError("invalid registration")
    try:
        source.validate_destination(path)
        if (stat.S_IMODE(path.parent.stat().st_mode) & 0o077 or path.is_symlink()
                or (path.exists() and (path.stat().st_nlink != 1 or not path.is_file()))):
            raise Unavailable("denied")
        binding = canonical({"source": registration.source, "project": registration.project})
        with closing(sqlite3.connect(path, timeout=1)) as db, db:
            db.executescript(_SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT binding, cursor, sequence FROM streams WHERE stream=?",
                             (registration.stream,)).fetchone()
            stored_binding, cursor, sequence = row or (binding, None, 0)
            if stored_binding != binding:
                raise Unavailable("conflict")
            page = source.read_page(registration, cursor, limit)
            if page is None:
                return Result("unobserved")
            if len(page.records) > limit:
                raise Unavailable("unsupported")
            initial = sequence
            for record in page.records:
                sequence = _append(db, registration, record, sequence, observed_at)
            db.execute("""
                INSERT INTO streams VALUES (?, ?, ?, ?)
                ON CONFLICT(stream) DO UPDATE SET cursor=excluded.cursor, sequence=excluded.sequence
            """, (registration.stream, binding, page.cursor, sequence))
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


def _append(db, registration, record, sequence, observed_at):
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
    previous = db.execute("SELECT projection_digest FROM latest WHERE stream=? AND record_key=?",
                          (registration.stream, record.key)).fetchone()
    if previous == (projection_digest,):
        return sequence
    db.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)", (
        registration.stream, candidate_sequence, registration.project,
        event_id, envelope, digest(envelope),
    ))
    db.execute("""
        INSERT INTO latest VALUES (?, ?, ?)
        ON CONFLICT(stream, record_key) DO UPDATE SET projection_digest=excluded.projection_digest
    """, (registration.stream, record.key, projection_digest))
    return candidate_sequence
