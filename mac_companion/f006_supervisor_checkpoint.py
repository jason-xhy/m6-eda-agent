"""Local F003 write authority and the external recovery protocol."""

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, ContextManager, Protocol
from uuid import uuid4

from mac_companion.f006_supervisor_projection import checkpoint_prefix, projection_checkpoint


class CheckpointAuthority(Protocol):
    directory: Path

    def current(self) -> str | None: ...

    def serialize(self) -> ContextManager: ...

    def advance(self, previous: str | None, candidate: str) -> None: ...

    def commit(self, previous: str | None, candidate: str, publish: Callable[[], None]) -> None:
        """Durably stage the pair, publish, then durably confirm the candidate."""

    def reconcile_value(self, actual: str) -> None:
        """Resolve only a durable predecessor or pending candidate."""


@dataclass(frozen=True)
class OwnedLedger:
    """Explicit trusted injection into the ordinary Supervisor write entry points."""

    path: Path
    authority: CheckpointAuthority

    def __post_init__(self):
        path = self.path.resolve()
        directory = self.authority.directory.resolve()
        if path.is_relative_to(directory) or directory.is_relative_to(path.parent):
            raise ValueError("F003 anchor must be outside the source recovery directory")
        object.__setattr__(self, "path", path)

    def checkpoint(self, db) -> str:
        return checkpoint_prefix(self.path) + projection_checkpoint(db)

    def commit(self, db, previous: str | None) -> None:
        db.execute("INSERT OR REPLACE INTO f006_owner_commit VALUES (1, ?)", (uuid4().hex,))
        self.authority.commit(previous, self.checkpoint(db), lambda: db.execute("COMMIT"))
