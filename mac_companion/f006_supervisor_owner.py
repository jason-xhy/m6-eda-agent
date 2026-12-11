"""F003-owned stage history and export checkpoint projection."""

from contextlib import closing
import hashlib
import math
from pathlib import Path

from f006_export.envelope import ID, canonical, matches, number
from mac_companion.supervisor import SupervisorError, _connect


def record_stage(path: Path, *, task_id: str, attempt: int, stage: str,
                 policy, now: float) -> None:
    """Record a transition using an owner-injected project stage policy."""
    if not number(attempt) or not matches(ID, stage) or not math.isfinite(now) or now < 0:
        raise SupervisorError("invalid stage transition")
    with closing(_connect(path)) as db:
        db.execute("BEGIN IMMEDIATE")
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
        db.commit()


def export_checkpoint(path: Path) -> str:
    """Return committed projection digest for the external recovery authority."""
    with closing(_connect(path)) as db:
        db.execute("BEGIN")
        return projection_checkpoint(db)


def projection_checkpoint(db) -> str:
    """Bind the projection tables within the same SQLite read transaction."""
    checkpoint = hashlib.sha256(b"f003-export-checkpoint-v1\n")
    for query in (
        "SELECT rowid,task_id,project_id,status,attempt_count,updated_at FROM tasks ORDER BY rowid",
        "SELECT task_id,attempt,candidate_commit FROM iteration_submissions ORDER BY task_id,attempt",
        """SELECT position,task_id,project_id,attempt,candidate_commit,occurred_at,previous_stage,stage
           FROM export_stages ORDER BY position""",
        "SELECT rowid,task_id FROM events ORDER BY rowid",
    ):
        checkpoint.update(canonical(query) + b"\n")
        for row in db.execute(query):
            checkpoint.update(canonical(list(row)) + b"\n")
    return checkpoint.hexdigest()
