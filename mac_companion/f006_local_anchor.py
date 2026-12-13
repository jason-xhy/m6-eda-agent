"""Local owner state, kept outside the source publication's recovery domain."""

from contextlib import closing, contextmanager
from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import sqlite3
import stat


@dataclass(frozen=True)
class LocalAnchor:
    directory: Path

    def _check_directory(self):
        info = self.directory.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077):
            raise ValueError("anchor directory must be private")

    @contextmanager
    def _lock_file(self, name):
        self._check_directory()
        fd = os.open(self.directory / name,
                     os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield lock

    def serialize(self):
        """Hold the source owner operation through checkpoint confirmation."""
        return self._lock_file("source-owner.lock")

    @contextmanager
    def _locked(self):
        with self._lock_file("owner.lock") as lock:
            with closing(sqlite3.connect(self.directory / "owner.sqlite")) as db:
                db.execute("PRAGMA synchronous=EXTRA")
                with db:
                    db.execute("""CREATE TABLE IF NOT EXISTS anchor (
                        id INTEGER PRIMARY KEY CHECK(id=1), current BLOB, pending BLOB)""")
                    db.execute("INSERT OR IGNORE INTO anchor VALUES (1, NULL, NULL)")
                os.fsync(lock.fileno())
                sync_directory(self.directory)
                yield db

    def current(self):
        path = (self.directory / "owner.sqlite").absolute()
        try:
            self._check_directory()
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                current, pending = self._state(db)
                return current if pending is None else None
        except (OSError, ValueError, sqlite3.Error):
            return None

    @staticmethod
    def _state(db):
        return db.execute("SELECT current,pending FROM anchor WHERE id=1").fetchone()

    def advance(self, previous, current):
        with self._locked() as db, db:
            if self._state(db) != (previous, None):
                raise ValueError("anchor predecessor conflict")
            db.execute("UPDATE anchor SET current=? WHERE id=1", (current,))

    def commit(self, previous, manifest, replace):
        with self._locked() as db:
            if self._state(db) != (previous, None):
                raise ValueError("anchor predecessor conflict")
            with db:
                db.execute("UPDATE anchor SET pending=? WHERE id=1", (manifest,))
            replace()
            with db:
                db.execute("UPDATE anchor SET current=pending,pending=NULL WHERE id=1")

    def is_current(self, manifest):
        return self.current() == manifest

    def reconcile_value(self, actual):
        """Resolve a source value while its owner holds the source transaction."""
        with self._locked() as db, db:
            current, pending = self._state(db)
            if actual != current and (pending is None or actual != pending):
                raise ValueError("unrecognized owner checkpoint")
            if pending is not None:
                db.execute("UPDATE anchor SET current=?,pending=NULL WHERE id=1", (actual,))

    def reconcile(self, directory):
        """Recover only the two outcomes of the recorded owner transaction."""
        with self._locked() as db:
            current, pending = self._state(db)
            try:
                with (directory / "manifest.json").open("rb") as source:
                    actual = source.read(16385)
            except FileNotFoundError:
                actual = None
            if actual != current and (pending is None or actual != pending):
                raise ValueError("unrecognized owner manifest")
            if pending is not None:
                sync_directory(directory)
                with db:
                    db.execute("UPDATE anchor SET current=?,pending=NULL WHERE id=1", (actual,))


def sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
