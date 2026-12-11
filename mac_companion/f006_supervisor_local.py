"""Opt-in local composition of the F003 ledger and F006 journal."""

from dataclasses import dataclass
from pathlib import Path

from f006_export.envelope import Registration
from f006_export.journal import CompleteStream, Result, Unavailable, collect
from mac_companion.f006_sources import F003Source, SqliteSource
from mac_companion.f006_supervisor_checkpoint import OwnedLedger


@dataclass(frozen=True)
class LocalSupervisorExport:
    ledger: OwnedLedger
    journal: Path

    def collect(self, registration: Registration, *, observed_at: str,
                stages_only: bool = False, limit: int = 100,
                complete_stream: CompleteStream | None = None) -> Result:
        """Select the registered ledger's external authority for every export."""
        raw = SqliteSource(self.ledger.path, "F003", registration.project,
                           registration.device, registration.stream, stages_only=stages_only,
                           require_owner_commit=True)
        try:
            source = F003Source.bind(raw, self.ledger.authority)
        except Unavailable as exc:
            return Result("unavailable", error=str(exc))
        return collect(self.journal, registration, source, observed_at=observed_at,
                       limit=limit, complete_stream=complete_stream)
