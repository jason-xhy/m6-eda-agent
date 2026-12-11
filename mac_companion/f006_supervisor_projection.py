"""Pure F003 projection checkpoint shared by the source owner and reader."""

import hashlib

from f006_export.envelope import canonical, digest


def checkpoint_prefix(path) -> str:
    """Bind a local authority to its designated source path."""
    return digest(canonical(["f003-local-authority-v1", str(path.resolve())])) + ":"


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
