"""Owner-side publication of one registered Watchdog scope."""

from dataclasses import dataclass
import os
from pathlib import Path
import stat
import tempfile
from typing import Protocol
import uuid

from f006_export.envelope import ID, canonical, decode, digest, matches, number, shape, timestamp
from mac_companion.f006_local_anchor import sync_directory


class WatchdogAnchor(Protocol):
    def commit(self, previous: bytes | None, manifest: bytes, replace) -> None:
        """Compare and replace within the authenticated device/stream registration.

        Serialize concurrent writers and reject stale predecessors, unauthorized
        membership and decreasing epochs or generations before calling replace.
        Retain the committed bytes outside the publication's recovery domain.
        A partially failed commit must leave verification unavailable until reconciled.
        """

    def is_current(self, manifest: bytes) -> bool:
        """Verify authentication and current commitment in the trusted registry."""


@dataclass(frozen=True)
class WatchdogOwner:
    directory: Path
    device: str
    stream: str
    project: str
    publisher: str
    members: frozenset[str]
    anchor: WatchdogAnchor

    def start(self, epoch: int | None = None) -> str:
        previous = self._current()
        old_epoch = 0 if previous is None else decode(previous)["epoch"]
        if epoch is None:
            epoch = old_epoch + 1
        if not number(epoch):
            raise ValueError("invalid session epoch")
        if epoch <= old_epoch:
            raise ValueError("non-increasing session epoch")
        session = uuid.uuid4().hex
        manifest = {**self._identity(), "session": session, "epoch": epoch, "scan": None}
        self._commit(previous, manifest)
        return session

    def publish(self, session: str, scan_at: str, workers: list[dict]) -> None:
        previous = self._current()
        if previous is None:
            raise ValueError("session has not started")
        manifest = decode(previous)
        if session != manifest["session"] or not timestamp(scan_at):
            raise ValueError("invalid session or scan time")
        seen = set()
        for worker in workers:
            if not shape(worker, {"worker_id", "phase", "raw_freshness", "heartbeat_at"}):
                raise ValueError("invalid worker observation")
            worker_id = worker["worker_id"]
            if not matches(ID, worker_id) or worker_id not in self.members or worker_id in seen:
                raise ValueError("invalid scope membership")
            if (worker["phase"] not in ("polling", "idle", "degraded", "stopped",
                                        "intake_complete", "unobserved")
                    or worker["raw_freshness"] not in ("recent", "stale", "unknown", "clock_anomaly")
                    or (worker["heartbeat_at"] is not None and not timestamp(worker["heartbeat_at"]))):
                raise ValueError("invalid worker observation")
            seen.add(worker_id)
        scan = manifest["scan"]
        generation = 1 if scan is None else scan["generation"] + 1
        if not number(generation):
            raise ValueError("invalid scan generation")
        snapshot = {key: value for key, value in manifest.items() if key not in {"scan", "members"}}
        raw = canonical({**snapshot, "generation": generation, "scan_at": scan_at, "workers": workers})
        decode(raw)
        sha = digest(raw)
        _durable_write(self.directory / (sha + ".json"), raw, immutable=True)
        self._commit(previous, {**manifest, "scan": {"generation": generation, "sha256": sha}})

    def _identity(self):
        if not all(matches(ID, value) for value in
                   (self.device, self.stream, self.project, self.publisher, *self.members)):
            raise ValueError("invalid registration")
        return {"version": "2", "device": self.device, "stream": self.stream,
                "project": self.project, "publisher": self.publisher, "members": sorted(self.members)}

    def check_directory(self):
        info = self.directory.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) & 0o077):
            raise ValueError("publication directory must be private")

    def _current(self):
        self.check_directory()
        try:
            with (self.directory / "manifest.json").open("rb") as source:
                raw = source.read(16385)
        except FileNotFoundError:
            return None
        if not self.anchor.is_current(raw):
            raise ValueError("publication is not current")
        manifest = decode(raw)
        if any(manifest.get(key) != value for key, value in self._identity().items()):
            raise ValueError("publication registration mismatch")
        return raw

    def _commit(self, previous, manifest):
        raw = canonical(manifest)
        decode(raw)
        path = self.directory / "manifest.json"
        self.anchor.commit(previous, raw, lambda: _durable_write(path, raw))


def _durable_write(path, raw, *, immutable=False):
    fd, name = tempfile.mkstemp(prefix=".watchdog-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as staging:
            staging.write(raw)
            staging.flush()
            os.fsync(staging.fileno())
        if immutable:
            try:
                os.link(name, path)
            except FileExistsError:
                with path.open("rb") as existing:
                    if existing.read(len(raw) + 1) != raw:
                        raise ValueError("immutable snapshot conflict") from None
        else:
            os.replace(name, path)
        sync_directory(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)
