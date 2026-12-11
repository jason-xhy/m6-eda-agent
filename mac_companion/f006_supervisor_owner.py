"""F003-owned stage history and export checkpoint projection."""

from contextlib import closing
import math
from pathlib import Path

from f006_export.envelope import ID, matches, number
from mac_companion.f006_supervisor_checkpoint import OwnedLedger
from mac_companion.f006_supervisor_projection import (
    checkpoint_prefix, commit_identity, projection_checkpoint,
)
from mac_companion.supervisor import SupervisorError, _connect, _write


def record_stage(path: Path | OwnedLedger, *, task_id: str, attempt: int, stage: str,
                 policy, now: float) -> None:
    """Record a transition using an owner-injected project stage policy."""
    if not number(attempt) or not matches(ID, stage) or not math.isfinite(now) or now < 0:
        raise SupervisorError("invalid stage transition")
    with _write(path) as db:
        task = db.execute("""
            SELECT project_id, status FROM tasks WHERE task_id=? AND attempt_count=?
        """, (task_id, attempt)).fetchone()
        if task is None or task[1] not in {"running", "awaiting_evaluation"}:
            raise SupervisorError("stage requires the current active attempt")
        project = task[0]
        initial, approved = policy(project)
        row = db.execute("""
            SELECT stage FROM export_stages WHERE task_id=? AND attempt=?
            ORDER BY position DESC LIMIT 1
        """, (task_id, attempt)).fetchone()
        previous = initial if row is None else row[0]
        if not matches(ID, previous) or previous not in approved or stage not in approved:
            raise SupervisorError("stage outside approved policy")
        if previous != stage:
            submission = db.execute("""
                SELECT candidate_commit FROM iteration_submissions WHERE task_id=? AND attempt=?
            """, (task_id, attempt)).fetchone()
            candidate = None if submission is None else submission[0]
            db.execute("""
                INSERT INTO export_stages
                    (task_id, project_id, attempt, candidate_commit, occurred_at, previous_stage, stage)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (task_id, project, attempt, candidate, now, previous, stage))


def enroll(ledger: OwnedLedger) -> None:
    """Explicit trusted enrollment of a locally established source baseline."""
    with ledger.authority.serialize(), closing(_connect(ledger)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        baseline = ledger.checkpoint(db)
        current = ledger.authority.current()
        if commit_identity(db) is not None:
            if baseline != current:
                raise SupervisorError("F003 owner checkpoint unavailable or inconsistent")
            return
        if current is None:
            ledger.authority.advance(None, baseline)
        elif current != baseline:
            raise SupervisorError("F003 enrollment baseline differs from authority")
        ledger.commit(db, baseline)


def reconcile(ledger: OwnedLedger) -> None:
    """Resolve an interrupted owner commit by comparing its exact durable outcomes."""
    if not ledger.path.is_file():
        raise SupervisorError("F003 source does not exist")
    with ledger.authority.serialize(), closing(_connect(ledger)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        ledger.authority.reconcile_value(ledger.checkpoint(db))


def export_checkpoint(path: Path) -> str:
    """Return committed projection digest for the external recovery authority."""
    with closing(_connect(path)) as db:
        db.execute("BEGIN")
        return projection_checkpoint(db)


def advance_checkpoint(path: Path, anchor, *, previous: str | None) -> str:
    """Attest the current committed projection after an authorized owner write.

    The caller must establish source provenance before enrollment or advancement.
    Do not use this operation to reconcile a source restored from backup.
    """
    source_directory = path.resolve().parent
    authority = anchor.directory.resolve()
    if not path.is_file():
        raise ValueError("F003 source does not exist")
    if source_directory.is_relative_to(authority) or authority.is_relative_to(source_directory):
        raise ValueError("F003 anchor must be outside the source recovery directory")
    prefix = checkpoint_prefix(path)
    # Serialize with F003 writers through the authority update, so an older view
    # cannot be installed after a concurrent newer commit.
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if commit_identity(db) is not None:
            raise SupervisorError("F003 owner commits require the transaction protocol")
        current = projection_checkpoint(db)
        anchor.advance(None if previous is None else prefix + previous, prefix + current)
    return current
