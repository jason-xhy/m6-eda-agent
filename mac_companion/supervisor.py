"""Durable, project-agnostic development supervisor state store.

This module schedules declarative engineering tasks. It does not execute shell
commands, model inference, arbitrary code, or privileged operations. Execution
is delegated to a separately authorized Builder/adapter. Expired leases become
'interrupted' and require explicit reconciliation; they are never replayed.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import stat
import time
from collections.abc import Callable, Mapping
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from factory_core.architecture import architecture_passed, validate_architecture_report
from factory_core.attestation import canonical_json, evaluation_statement, parse_attestation
from factory_core.evaluation import TEST_SUITES as _TEST_SUITES
from factory_core.evaluation import both_passed as _both_passed
from factory_core.evaluation import iteration_reports
from factory_core.result import ResultBinding
from factory_core.semantic import (
    semantic_passed,
    validate_semantic_contract,
    validate_semantic_verdict,
)
from factory_core.task import ACTOR_ID as _ACTOR_ID
from factory_core.task import PROJECT_ID as _PROJECT_ID
from factory_core.task import TASK_ID as _TASK_ID
from factory_core.task import validate_claim, validate_task

from mac_companion.ci_evidence import EvidenceError, Policy, verify_run
from mac_companion.evaluator_attestation import AttestationError
from mac_companion.evaluator_attestation import verify as verify_attestation
from mac_companion.f006_supervisor_checkpoint import OwnedLedger
from mac_companion.f006_supervisor_projection import commit_identity
from mac_companion.semantic_checkers import APPROVED_DETERMINISTIC_CHECKERS

_SHA256 = re.compile(r"^[0-9a-f]{64}$")

_TERMINAL = {"completed", "failed", "cancelled", "blocked"}
_STATES = {
    "waiting_approval", "queued", "ready", "running", "awaiting_evaluation",
    "interrupted", "blocked", "completed", "failed", "cancelled",
}


class SupervisorError(ValueError):
    pass


def _stamp(value: float | None = None) -> float:
    if value is None:
        return datetime.now(timezone.utc).timestamp()
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise SupervisorError("timestamp must be finite and nonnegative")
    return float(value)


def _canonical(value: Any, *, limit: int, field: str) -> tuple[str, str]:
    try:
        return canonical_json(value, limit=limit, field=field)
    except ValueError as exc:
        raise SupervisorError(str(exc)) from exc


def _storage_path(path: Path | OwnedLedger) -> Path:
    return path.path if isinstance(path, OwnedLedger) else path


def _enable_wal(db: sqlite3.Connection, *, retry_initialization: bool) -> None:
    deadline = time.monotonic() + 1.0
    while True:
        try:
            db.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as exc:
            remaining = deadline - time.monotonic()
            if (not retry_initialization or exc.sqlite_errorcode != sqlite3.SQLITE_BUSY
                    or remaining <= 0):
                raise
            # The mode change can return BUSY immediately despite the
            # connection's busy timeout. No task transaction has started.
            time.sleep(min(0.02, remaining))


def _connect(path: Path | OwnedLedger, *, retry_initialization: bool = False) -> sqlite3.Connection:
    path = _storage_path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if stat.S_IMODE(path.parent.stat().st_mode) & 0o077:
        raise SupervisorError("supervisor state directory must be private (0700)")
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    try:
        path.chmod(0o600)
        _enable_wal(db, retry_initialization=retry_initialization)
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            title TEXT NOT NULL,
            objective TEXT NOT NULL,
            acceptance_json TEXT NOT NULL,
            constraints_json TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            payload_sha256 TEXT NOT NULL,
            required_capabilities_json TEXT NOT NULL,
            priority INTEGER NOT NULL,
            requires_approval INTEGER NOT NULL,
            approved_by TEXT,
            status TEXT NOT NULL,
            builder_id TEXT,
            workspace_id TEXT,
            lease_until REAL,
            attempt_count INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL,
            checkpoint_json TEXT,
            checkpoint_sha256 TEXT,
            last_error_code TEXT,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS export_stages (
            position INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            project_id TEXT NOT NULL,
            attempt INTEGER NOT NULL,
            candidate_commit TEXT,
            occurred_at REAL NOT NULL,
            previous_stage TEXT NOT NULL,
            stage TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS f006_owner_commit (
            id INTEGER PRIMARY KEY CHECK(id=1),
            token TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS dependencies (
            task_id TEXT NOT NULL REFERENCES tasks(task_id),
            depends_on TEXT NOT NULL REFERENCES tasks(task_id),
            PRIMARY KEY(task_id, depends_on),
            CHECK(task_id != depends_on)
        );
        CREATE TABLE IF NOT EXISTS events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL REFERENCES tasks(task_id),
            actor_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            details_json TEXT NOT NULL,
            details_sha256 TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS evaluations (
            evaluation_id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL REFERENCES tasks(task_id),
            evaluator_id TEXT NOT NULL,
            evaluator_workspace_id TEXT NOT NULL,
            verdict TEXT NOT NULL,
            evidence_json TEXT NOT NULL,
            evidence_sha256 TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS iteration_submissions (
            task_id TEXT NOT NULL REFERENCES tasks(task_id),
            attempt INTEGER NOT NULL,
            candidate_commit TEXT NOT NULL,
            evidence_json TEXT NOT NULL,
            evidence_sha256 TEXT NOT NULL,
            PRIMARY KEY(task_id, attempt)
        );
        CREATE TABLE IF NOT EXISTS iteration_test_runs (
            task_id TEXT NOT NULL REFERENCES tasks(task_id),
            attempt INTEGER NOT NULL,
            role TEXT NOT NULL,
            suite TEXT NOT NULL,
            run_ref TEXT NOT NULL,
            PRIMARY KEY(task_id, run_ref),
            UNIQUE(task_id, attempt, role, suite)
        );
        CREATE TABLE IF NOT EXISTS ci_policies (
            project_id TEXT PRIMARY KEY,
            repository TEXT NOT NULL,
            workflow_id INTEGER NOT NULL,
            workflow_blob_sha TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS verified_iteration_ci (
            task_id TEXT NOT NULL REFERENCES tasks(task_id),
            attempt INTEGER NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('builder','evaluator')),
            candidate_commit TEXT NOT NULL,
            repository TEXT NOT NULL,
            run_id INTEGER NOT NULL,
            reports_sha256 TEXT NOT NULL,
            submission_sha256 TEXT NOT NULL,
            verified_at REAL NOT NULL,
            PRIMARY KEY(task_id, attempt, role),
            UNIQUE(repository, run_id)
        );
        CREATE TABLE IF NOT EXISTS worker_heartbeats (
            worker TEXT PRIMARY KEY,
            phase TEXT NOT NULL,
            observed_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS governance_policies (
            project_id TEXT PRIMARY KEY,
            rules_sha256 TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS evaluator_keys (
            project_id TEXT NOT NULL,
            key_id TEXT NOT NULL,
            evaluator_id TEXT NOT NULL,
            public_key TEXT NOT NULL,
            PRIMARY KEY(project_id, key_id),
            UNIQUE(project_id, public_key)
        );
        CREATE TABLE IF NOT EXISTS evaluation_attestations (
            statement_sha256 TEXT PRIMARY KEY,
            task_id TEXT NOT NULL REFERENCES tasks(task_id),
            attempt INTEGER NOT NULL,
            evaluator_id TEXT NOT NULL,
            key_id TEXT NOT NULL,
            signature TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS semantic_checkers (
            project_id TEXT NOT NULL,
            checker_id TEXT NOT NULL,
            checker_version TEXT NOT NULL,
            PRIMARY KEY(project_id, checker_id)
        );
        CREATE TABLE IF NOT EXISTS evidence_invalidations (
            invalidation_id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL REFERENCES tasks(task_id),
            attempt INTEGER NOT NULL,
            reason_code TEXT NOT NULL,
            evidence_ref TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            created_at REAL NOT NULL,
            UNIQUE(task_id, attempt, reason_code, evidence_ref)
        );
        CREATE TABLE IF NOT EXISTS evaluator_key_revocations (
            project_id TEXT NOT NULL,
            key_id TEXT NOT NULL,
            reason_code TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            revoked_at REAL NOT NULL,
            PRIMARY KEY(project_id, key_id)
        );
        CREATE TABLE IF NOT EXISTS attempt_revocations (
            task_id TEXT NOT NULL REFERENCES tasks(task_id),
            attempt INTEGER NOT NULL,
            builder_id TEXT NOT NULL,
            workspace_id TEXT NOT NULL,
            reason_code TEXT NOT NULL,
            actor_id TEXT NOT NULL,
            revoked_at REAL NOT NULL,
            PRIMARY KEY(task_id, attempt)
        );
        CREATE INDEX IF NOT EXISTS idx_tasks_schedule
            ON tasks(status, priority DESC, created_at);
        CREATE INDEX IF NOT EXISTS idx_events_task
            ON events(task_id, event_id);
        """)
    except BaseException:
        db.close()
        raise
    return db


@contextmanager
def _write(path: Path | OwnedLedger, *, retry_initialization: bool = False):
    owned = isinstance(path, OwnedLedger)
    guard = path.authority.serialize() if owned else nullcontext()
    with guard, closing(_connect(path, retry_initialization=retry_initialization)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        enrolled = commit_identity(db) is not None
        if owned != enrolled:
            raise SupervisorError("F003 owner binding required")
        previous = None
        if owned:
            previous = path.checkpoint(db)
            if path.authority.current() != previous:
                raise SupervisorError("F003 owner checkpoint unavailable or inconsistent")
        yield db
        if owned and db.total_changes:
            path.commit(db, previous)


def _event(db: sqlite3.Connection, task_id: str, actor_id: str,
           event_type: str, details: dict, stamp: float) -> None:
    if not isinstance(actor_id, str) or not _ACTOR_ID.fullmatch(actor_id):
        raise SupervisorError("invalid actor_id")
    encoded, digest = _canonical(details, limit=16_384, field="event details")
    db.execute(
        """INSERT INTO events(task_id, actor_id, event_type, details_json,
           details_sha256, created_at) VALUES (?, ?, ?, ?, ?, ?)""",
        (task_id, actor_id, event_type, encoded, digest, stamp),
    )


def _upstream_tasks(db: sqlite3.Connection, task_id: str) -> list[str]:
    visited: set[str] = set()
    queue = [
        row[0]
        for row in db.execute("SELECT depends_on FROM dependencies WHERE task_id=? ORDER BY depends_on", (task_id,))
    ]
    order: list[str] = []
    while queue:
        current = queue.pop(0)
        if current in visited:
            continue
        visited.add(current)
        order.append(current)
        for (parent,) in db.execute(
            "SELECT depends_on FROM dependencies WHERE task_id=? ORDER BY depends_on", (current,)
        ):
            if parent not in visited:
                queue.append(parent)
    return order


def _downstream_tasks(db: sqlite3.Connection, task_id: str) -> list[str]:
    visited: set[str] = set()
    queue = [
        row[0]
        for row in db.execute("SELECT task_id FROM dependencies WHERE depends_on=? ORDER BY task_id", (task_id,))
    ]
    order: list[str] = []
    while queue:
        current = queue.pop(0)
        if current in visited:
            continue
        visited.add(current)
        order.append(current)
        for (child,) in db.execute(
            "SELECT task_id FROM dependencies WHERE depends_on=? ORDER BY task_id", (current,)
        ):
            if child not in visited:
                queue.append(child)
    return order


def _has_upstream_invalidation(db: sqlite3.Connection, task_id: str) -> bool:
    for upstream in _upstream_tasks(db, task_id):
        if db.execute("SELECT 1 FROM evidence_invalidations WHERE task_id=? LIMIT 1", (upstream,)).fetchone():
            return True
    return False


def _is_attempt_revoked(db: sqlite3.Connection, task_id: str, attempt: int) -> bool:
    return (
        db.execute(
            "SELECT 1 FROM attempt_revocations WHERE task_id=? AND attempt=? LIMIT 1",
            (task_id, attempt),
        ).fetchone()
        is not None
    )


def _refresh_readiness(db: sqlite3.Connection, stamp: float) -> None:
    rows = db.execute(
        "SELECT task_id FROM tasks WHERE status='queued'"
    ).fetchall()
    for (task_id,) in rows:
        deps = db.execute(
            """SELECT t.status FROM dependencies d
               JOIN tasks t ON t.task_id=d.depends_on WHERE d.task_id=?""",
            (task_id,),
        ).fetchall()
        states = [row[0] for row in deps]
        if any(state in _TERMINAL - {"completed"} for state in states):
            db.execute(
                "UPDATE tasks SET status='blocked', last_error_code='DEPENDENCY_FAILED', updated_at=? WHERE task_id=?",
                (stamp, task_id),
            )
            _event(db, task_id, "supervisor", "dependency_blocked", {}, stamp)
        elif _has_upstream_invalidation(db, task_id):
            db.execute(
                "UPDATE tasks SET status='blocked', last_error_code='UPSTREAM_EVIDENCE_INVALIDATED', updated_at=? WHERE task_id=?",
                (stamp, task_id),
            )
            _event(db, task_id, "supervisor", "upstream_evidence_invalidated", {}, stamp)
        elif all(state == "completed" for state in states):
            db.execute(
                "UPDATE tasks SET status='ready', updated_at=? WHERE task_id=?",
                (stamp, task_id),
            )
            _event(db, task_id, "supervisor", "ready", {}, stamp)


def _check_exclusive_project_task(db: sqlite3.Connection, project_id: str, task_id: str) -> None:
    if db.execute("SELECT 1 FROM tasks WHERE project_id=? AND task_id<>? LIMIT 1",
                  (project_id, task_id)).fetchone():
        raise SupervisorError("task root ownership conflict: another project task is registered")


def create_task(path: Path | OwnedLedger, *, task_id: str, project_id: str, kind: str,
                title: str, objective: str, acceptance_criteria: list[str],
                payload: dict[str, Any] | None = None,
                constraints: dict[str, Any] | None = None,
                required_capabilities: list[str] | None = None,
                depends_on: list[str] | None = None, priority: int = 50,
                requires_approval: bool = False, max_attempts: int = 3,
                actor_id: str = "supervisor", now: float | None = None,
                exclusive_project_task: bool = False) -> dict:
    """Create an immutable task specification; no executable code is accepted."""
    try:
        capabilities, dependencies = validate_task(
            task_id=task_id, project_id=project_id, kind=kind, title=title, objective=objective,
            acceptance_criteria=acceptance_criteria, priority=priority,
            requires_approval=requires_approval, max_attempts=max_attempts,
            actor_id=actor_id, required_capabilities=required_capabilities, depends_on=depends_on,
        )
    except ValueError as exc:
        raise SupervisorError(str(exc)) from exc
    payload = {} if payload is None else payload
    constraints = {} if constraints is None else constraints
    acceptance_json, _ = _canonical(acceptance_criteria, limit=32_768, field="acceptance criteria")
    constraints_json, _ = _canonical(constraints, limit=32_768, field="constraints")
    payload_json, payload_digest = _canonical(payload, limit=65_536, field="payload")
    capabilities_json, _ = _canonical(capabilities, limit=8_192, field="capabilities")
    stamp = _stamp(now)
    status = "waiting_approval" if requires_approval else "queued"

    with _write(path, retry_initialization=exclusive_project_task) as db:
        if exclusive_project_task:
            _check_exclusive_project_task(db, project_id, task_id)
        if db.execute("SELECT 1 FROM tasks WHERE task_id=?", (task_id,)).fetchone():
            raise SupervisorError("task_id already exists")
        for dependency in dependencies:
            if db.execute("SELECT 1 FROM tasks WHERE task_id=?", (dependency,)).fetchone() is None:
                raise SupervisorError("dependency task does not exist")
        db.execute(
            """INSERT INTO tasks(
                task_id, project_id, kind, title, objective, acceptance_json,
                constraints_json, payload_json, payload_sha256,
                required_capabilities_json, priority, requires_approval, status,
                max_attempts, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (task_id, project_id, kind, title.strip(), objective.strip(),
             acceptance_json, constraints_json, payload_json, payload_digest,
             capabilities_json, priority, int(requires_approval), status,
             max_attempts, stamp, stamp),
        )
        for dependency in dependencies:
            db.execute("INSERT INTO dependencies(task_id, depends_on) VALUES (?, ?)",
                       (task_id, dependency))
        _event(db, task_id, actor_id, "created", {
            "project_id": project_id, "kind": kind, "priority": priority,
            "requires_approval": requires_approval, "payload_sha256": payload_digest,
            "depends_on": dependencies,
        }, stamp)
        _refresh_readiness(db, stamp)
    return get_task(path, task_id)


def approve_task(path: Path | OwnedLedger, *, task_id: str, approver_id: str,
                 now: float | None = None) -> dict:
    stamp = _stamp(now)
    if (not isinstance(approver_id, str) or not _ACTOR_ID.fullmatch(approver_id)
            or approver_id in {"supervisor", "builder", "evaluator"}):
        raise SupervisorError("approver must be an identified human or external approver")
    with _write(path) as db:
        row = db.execute("SELECT status FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            raise SupervisorError("unknown task_id")
        if row[0] != "waiting_approval":
            raise SupervisorError("task is not awaiting approval")
        db.execute(
            "UPDATE tasks SET status='queued', approved_by=?, updated_at=? WHERE task_id=?",
            (approver_id, stamp, task_id),
        )
        _event(db, task_id, approver_id, "approved", {}, stamp)
        _refresh_readiness(db, stamp)
    return get_task(path, task_id)


def _expire_running(db: sqlite3.Connection, stamp: float) -> list[str]:
    """Caller owns a write transaction. Preserve expired owner in the audit event."""
    rows = db.execute(
        """SELECT task_id, builder_id, workspace_id, attempt_count, lease_until
           FROM tasks WHERE status='running' AND lease_until<=?
           ORDER BY task_id""", (stamp,),
    ).fetchall()
    for task_id, builder_id, workspace_id, attempt, lease_until in rows:
        db.execute(
            """UPDATE tasks SET status='interrupted', builder_id=NULL,
               workspace_id=NULL, lease_until=NULL, last_error_code='LEASE_EXPIRED',
               updated_at=? WHERE task_id=? AND status='running'""",
            (stamp, task_id),
        )
        _event(db, task_id, "supervisor", "lease_expired", {
            "builder_id": builder_id, "workspace_id": workspace_id,
            "attempt": attempt, "lease_until": lease_until,
        }, stamp)
    return [row[0] for row in rows]


def recover_expired_tasks(path: Path | OwnedLedger, *, now: float | None = None) -> list[str]:
    """Expire execution leases even when there are no new tasks or claims."""
    stamp = _stamp(now)
    with _write(path) as db:
        expired = _expire_running(db, stamp)
        _refresh_readiness(db, stamp)
        return expired


@contextmanager
def _running_attempt_transaction(path: Path | OwnedLedger, *, task_id: str, attempt: int, builder_id: str,
                                workspace_id: str, lease_until: float, clock,
                                require_live_lease: bool = True):
    """Serialize attempt-owned data writes with changes in Supervisor state."""
    with _write(path) as db:
        current = db.execute(
            """SELECT attempt_count, builder_id, workspace_id, lease_until FROM tasks
               WHERE task_id=? AND status='running'
               AND (requires_approval=0 OR approved_by<>'')""",
            (task_id,),
        ).fetchone()
        if current != (attempt, builder_id, workspace_id, lease_until):
            raise SupervisorError("attempt changed before local commit")

        def check_deadline():
            now = clock()
            if now is None:
                raise SupervisorError("attempt expired before local commit")
            stamp = _stamp(now)
            if stamp >= lease_until:
                raise SupervisorError("attempt expired before local commit")
            return stamp

        if require_live_lease:
            check_deadline()
        yield db, check_deadline


@contextmanager
def fence_running_attempt(path: Path | OwnedLedger, *, task_id: str, attempt: int, builder_id: str,
                          workspace_id: str, lease_until: float, clock):
    """Fence a destination commit without exposing the Supervisor transaction.

    Acquire the destination write transaction first and check the deadline
    before committing it. No external I/O belongs inside.
    """
    with _running_attempt_transaction(path, task_id=task_id, attempt=attempt,
                                     builder_id=builder_id, workspace_id=workspace_id,
                                     lease_until=lease_until, clock=clock) as (_, check_deadline):
        yield check_deadline


def apply_running_attempt_write(path: Path | OwnedLedger, *, task_id: str, attempt: int, builder_id: str,
                                workspace_id: str, lease_until: float, clock, write,
                                require_live_lease: bool = True):
    """Run an A-owned ledger write in the same transaction as the attempt fence.

    The trusted local writer may use the connection for its own tables. It must
    not retain it, commit, or perform external I/O. Supervisor owns the commit
    and rollback, and the writer checks its deadlines inside this fence.
    Only writes that close admission may opt out of the initial time check.
    The running attempt and lease identity must still match under the lock.
    """
    with _running_attempt_transaction(path, task_id=task_id, attempt=attempt,
                                      builder_id=builder_id, workspace_id=workspace_id,
                                      lease_until=lease_until, clock=clock,
                                      require_live_lease=require_live_lease) as (db, check_lease):
        return write(db, check_lease)


def claim_started_at(path: Path | OwnedLedger, *, task_id: str, attempt: int) -> float | None:
    """Read the active attempt's original claim time, unaffected by heartbeat."""
    with closing(_connect(path)) as db:
        row = db.execute(
            """SELECT events.created_at FROM tasks JOIN events USING(task_id)
               WHERE tasks.task_id=? AND tasks.status='running' AND tasks.attempt_count=?
                 AND events.event_type='claimed'
               ORDER BY events.event_id DESC LIMIT 1""",
            (task_id, attempt),
        ).fetchone()
    return row[0] if row else None


def record_worker_heartbeat(path: Path | OwnedLedger, *, worker: str, phase: str,
                            now: float | None = None) -> None:
    """Record a trusted local worker's observation, not proof of exclusive ownership."""
    if worker not in ("daemon-a", "daemon-b"):
        raise SupervisorError("unknown worker")
    if phase not in ("polling", "idle", "degraded", "stopped", "intake_complete"):
        raise SupervisorError("unknown worker phase")
    stamp = _stamp(now)
    with _write(path) as db:
        db.execute(
            """INSERT INTO worker_heartbeats(worker, phase, observed_at) VALUES (?, ?, ?)
               ON CONFLICT(worker) DO UPDATE SET phase=excluded.phase,
               observed_at=excluded.observed_at
               WHERE excluded.observed_at>=worker_heartbeats.observed_at""",
            (worker, phase, stamp),
        )


def runtime_summary(path: Path | OwnedLedger, *, now: float | None = None,
                    heartbeat_timeout: int = 180, progress_timeout: int = 900) -> dict:
    """Counts only: no project contents, actor IDs, prompts, or filesystem paths."""
    summary, _ = _runtime_scan(path, now=now, heartbeat_timeout=heartbeat_timeout,
                               progress_timeout=progress_timeout)
    return summary


def _runtime_scan(path, *, now, heartbeat_timeout, progress_timeout):
    """Return legacy summary and heartbeat times from one read transaction."""
    for value in (heartbeat_timeout, progress_timeout):
        if type(value) is not int or not 10 <= value <= 86_400:
            raise SupervisorError("runtime timeout out of range")
    stamp = _stamp(now)
    with closing(_connect(path)) as db:
        db.execute("BEGIN")
        counts = dict(db.execute("SELECT status, count(*) FROM tasks GROUP BY status"))
        workers = dict((name, (phase, observed)) for name, phase, observed in
                       db.execute("SELECT worker, phase, observed_at FROM worker_heartbeats"))
        stalled = db.execute(
            """SELECT count(*) FROM tasks t WHERE t.status='running' AND
               COALESCE((SELECT max(e.created_at) FROM events e
                         WHERE e.task_id=t.task_id AND e.event_type IN
                         ('claimed','checkpoint_saved')), t.updated_at)<=?""",
            (stamp-progress_timeout,),
        ).fetchone()[0]
        overdue = dict(db.execute(
            """SELECT status, count(*) FROM tasks
               WHERE status IN ('ready','awaiting_evaluation') AND updated_at<=?
               GROUP BY status""", (stamp-progress_timeout,),
        ))
    result = {}
    for worker in ("daemon-a", "daemon-b"):
        if worker not in workers:
            result[worker] = {"phase": "unobserved", "freshness": "unknown"}
            continue
        phase, observed = workers[worker]
        age = stamp-observed
        freshness = ("clock_anomaly" if age < 0 else "stale" if age >= heartbeat_timeout
                     else "recent")
        result[worker] = {"phase": phase, "freshness": freshness}
    summary = {"task_counts": {k: counts.get(k, 0) for k in sorted(_STATES)},
               "workers": result, "running_without_progress": stalled,
               "overdue_ready": overdue.get("ready", 0),
               "overdue_evaluation": overdue.get("awaiting_evaluation", 0)}
    return summary, {name: observed for name, (_, observed) in workers.items()}


def claim_next(path: Path | OwnedLedger, *, builder_id: str, workspace_id: str,
               now: float | None = None, lease_seconds: int = 300,
               target_task_id: str | None = None,
               expected_payload_sha256: str | None = None,
               expected_attempt_count: int | None = None) -> dict | None:
    """Claim next ready task, or an exact task with an immutable payload/attempt pin.

    Expired running tasks become interrupted, not replayed. Targeted claims
    never fall back to a different task; pins are supplied by trusted runtime.
    """
    try:
        targeted = validate_claim(
            target_task_id=target_task_id, expected_payload_sha256=expected_payload_sha256,
            expected_attempt_count=expected_attempt_count, builder_id=builder_id,
            workspace_id=workspace_id, lease_seconds=lease_seconds,
        )
    except ValueError as exc:
        raise SupervisorError(str(exc)) from exc
    stamp = _stamp(now)
    with _write(path) as db:
        _expire_running(db, stamp)
        _refresh_readiness(db, stamp)
        if targeted:
            row = db.execute(
                """SELECT task_id, payload_json FROM tasks WHERE status='ready'
                   AND task_id=? AND payload_sha256=? AND attempt_count=?
                   AND attempt_count<max_attempts
                   AND (requires_approval=0 OR approved_by IS NOT NULL)""",
                (target_task_id, expected_payload_sha256, expected_attempt_count),
            ).fetchone()
            if row is not None and hashlib.sha256(row[1].encode("utf-8")).hexdigest() != expected_payload_sha256:
                raise SupervisorError("stored task payload digest mismatch")
        else:
            row = db.execute(
                """SELECT task_id FROM tasks WHERE status='ready'
                   ORDER BY priority DESC, created_at ASC, task_id ASC LIMIT 1"""
            ).fetchone()
        if row is None:
            return None
        task_id = row[0]
        db.execute(
            """UPDATE tasks SET status='running', builder_id=?, workspace_id=?,
               lease_until=?, attempt_count=attempt_count+1, updated_at=?
               WHERE task_id=? AND status='ready'""",
            (builder_id, workspace_id, stamp + lease_seconds, stamp, task_id),
        )
        _event(db, task_id, builder_id, "claimed", {
            "workspace_id": workspace_id, "lease_until": stamp + lease_seconds,
        }, stamp)
    return get_task(path, task_id, include_payload=True)


def heartbeat(path: Path | OwnedLedger, *, task_id: str, builder_id: str,
              now: float | None = None, lease_seconds: int = 300) -> float:
    if type(lease_seconds) is not int or not 30 <= lease_seconds <= 86_400:
        raise SupervisorError("lease_seconds out of range")
    stamp = _stamp(now)
    until = stamp + lease_seconds
    with _write(path) as db:
        cursor = db.execute(
            """UPDATE tasks SET lease_until=?, updated_at=?
               WHERE task_id=? AND status='running' AND builder_id=? AND lease_until>?""",
            (until, stamp, task_id, builder_id, stamp),
        )
        if cursor.rowcount != 1:
            raise SupervisorError("task lease is not owned or has expired")
        return until


def save_checkpoint(path: Path | OwnedLedger, *, task_id: str, builder_id: str,
                    checkpoint: dict[str, Any], now: float | None = None) -> str:
    encoded, digest = _canonical(checkpoint, limit=65_536, field="checkpoint")
    stamp = _stamp(now)
    with _write(path) as db:
        row = db.execute(
            "SELECT lease_until FROM tasks WHERE task_id=? AND status='running' AND builder_id=?",
            (task_id, builder_id),
        ).fetchone()
        if row is None or row[0] is None or row[0] <= stamp:
            raise SupervisorError("task lease is not owned or has expired")
        db.execute(
            """UPDATE tasks SET checkpoint_json=?, checkpoint_sha256=?, updated_at=?
               WHERE task_id=?""",
            (encoded, digest, stamp, task_id),
        )
        _event(db, task_id, builder_id, "checkpoint_saved", {"sha256": digest}, stamp)
        return digest


def _iteration_reports(evidence: dict, attempt: int, *, candidate: str | None = None) -> dict:
    try:
        return iteration_reports(evidence, attempt, candidate=candidate)
    except ValueError as exc:
        raise SupervisorError(str(exc)) from exc


def _store_test_runs(db, task_id: str, attempt: int, role: str, reports: dict) -> None:
    for suite in _TEST_SUITES:
        ref = reports[suite]["run_ref"]
        if db.execute("SELECT 1 FROM iteration_test_runs WHERE task_id=? AND run_ref=?",
                      (task_id, ref)).fetchone():
            raise SupervisorError("test run reference already used for this task")
        db.execute(
            """INSERT INTO iteration_test_runs(task_id, attempt, role, suite, run_ref)
               VALUES (?, ?, ?, ?, ?)""",
            (task_id, attempt, role, suite, ref),
        )


def submit_for_evaluation(path: Path | OwnedLedger, *, task_id: str, builder_id: str,
                          evidence: dict[str, Any], now: float | None = None) -> str:
    encoded, digest = _canonical(evidence, limit=65_536, field="evidence")
    stamp = _stamp(now)
    with _write(path) as db:
        ev_attempt = evidence.get("attempt") if isinstance(evidence, dict) else None
        if type(ev_attempt) is int and ev_attempt >= 1 and _is_attempt_revoked(db, task_id, ev_attempt):
            raise SupervisorError("attempt lease revoked; late submission rejected")
        row = db.execute(
            """SELECT lease_until, attempt_count FROM tasks
               WHERE task_id=? AND status='running' AND builder_id=?""",
            (task_id, builder_id),
        ).fetchone()
        if row is None or row[0] is None or row[0] <= stamp:
            cur = db.execute("SELECT attempt_count FROM tasks WHERE task_id=?", (task_id,)).fetchone()
            if cur is not None and _is_attempt_revoked(db, task_id, cur[0]):
                raise SupervisorError("attempt lease revoked; late submission rejected")
            raise SupervisorError("task lease is not owned or has expired")
        attempt = row[1]
        if _is_attempt_revoked(db, task_id, attempt):
            raise SupervisorError("attempt lease revoked; late submission rejected")
        reports = _iteration_reports(evidence, attempt)
        _store_test_runs(db, task_id, attempt, "builder", reports)
        db.execute(
            """INSERT INTO iteration_submissions(task_id, attempt, candidate_commit,
               evidence_json, evidence_sha256) VALUES (?, ?, ?, ?, ?)""",
            (task_id, attempt, reports["candidate_commit"], encoded, digest),
        )
        db.execute(
            """UPDATE tasks SET status='awaiting_evaluation', lease_until=NULL,
               updated_at=? WHERE task_id=?""",
            (stamp, task_id),
        )
        _event(db, task_id, builder_id, "submitted_for_evaluation",
               {"evidence_sha256": digest, "attempt": attempt,
                "candidate_commit": reports["candidate_commit"],
                "both_tests_passed": _both_passed(reports)}, stamp)
        return digest


def configure_ci_policy(path: Path | OwnedLedger, *, project_id: str, policy: Policy) -> None:
    """Trusted local provisioning only. Never call from a cloud task or Builder."""
    if (not isinstance(project_id, str) or not _PROJECT_ID.fullmatch(project_id)
            or not isinstance(policy, Policy)):
        raise SupervisorError("invalid local CI policy")
    values = (policy.repository, policy.workflow_id, policy.workflow_blob_sha)
    with _write(path) as db:
        old = db.execute(
            "SELECT repository, workflow_id, workflow_blob_sha FROM ci_policies WHERE project_id=?",
            (project_id,),
        ).fetchone()
        if old is not None:
            if old != values:
                raise SupervisorError("CI policy already pinned; separate reviewed migration required")
            return
        db.execute(
            "INSERT INTO ci_policies(project_id, repository, workflow_id, workflow_blob_sha) VALUES (?,?,?,?)",
            (project_id, *values),
        )


def configure_governance_policy(path: Path | OwnedLedger, *, project_id: str,
                                rules_sha256: str,
                                evaluators: dict[str, tuple[str, str]]) -> None:
    """Trusted local provisioning only. Never call from a cloud task, Builder or Evaluator."""
    if not isinstance(project_id, str) or not _PROJECT_ID.fullmatch(project_id):
        raise SupervisorError("invalid project_id")
    if not isinstance(rules_sha256, str) or not _SHA256.fullmatch(rules_sha256):
        raise SupervisorError("invalid rules_sha256")
    if not isinstance(evaluators, dict) or not 1 <= len(evaluators) <= 10:
        raise SupervisorError("invalid evaluators mapping")
    normalized: dict[str, tuple[str, str]] = {}
    for key_id, entry in evaluators.items():
        if not isinstance(key_id, str) or not _ACTOR_ID.fullmatch(key_id):
            raise SupervisorError("invalid evaluator key_id")
        if not isinstance(entry, tuple) or len(entry) != 2:
            raise SupervisorError("invalid evaluator key entry")
        evaluator_id, public_key = entry
        if (not isinstance(evaluator_id, str) or not _ACTOR_ID.fullmatch(evaluator_id)
                or not isinstance(public_key, str) or not _SHA256.fullmatch(public_key)):
            raise SupervisorError("invalid evaluator identity or public key")
        normalized[key_id] = (evaluator_id, public_key)
    if len({pub for _, pub in normalized.values()}) != len(normalized):
        raise SupervisorError("duplicate evaluator public key")
    with _write(path) as db:
        old_policy = db.execute(
            "SELECT rules_sha256 FROM governance_policies WHERE project_id=?",
            (project_id,),
        ).fetchone()
        if old_policy is not None:
            old_keys = {
                row[0]: (row[1], row[2])
                for row in db.execute(
                    "SELECT key_id, evaluator_id, public_key FROM evaluator_keys WHERE project_id=?",
                    (project_id,),
                ).fetchall()
            }
            if old_policy[0] != rules_sha256 or old_keys != normalized:
                raise SupervisorError("governance policy already pinned; separate reviewed migration required")
            return
        db.execute(
            "INSERT INTO governance_policies(project_id, rules_sha256) VALUES (?, ?)",
            (project_id, rules_sha256),
        )
        for key_id, (evaluator_id, public_key) in normalized.items():
            db.execute(
                """INSERT INTO evaluator_keys(project_id, key_id, evaluator_id, public_key)
                   VALUES (?, ?, ?, ?)""",
                (project_id, key_id, evaluator_id, public_key),
            )


def configure_semantic_checkers(path: Path | OwnedLedger, *, project_id: str,
                                checkers: dict[str, str]) -> None:
    """Trusted local provisioning only. Never call from a cloud task, Builder or Evaluator."""
    if not isinstance(project_id, str) or not _PROJECT_ID.fullmatch(project_id):
        raise SupervisorError("invalid project_id")
    if not isinstance(checkers, dict) or not 1 <= len(checkers) <= 20:
        raise SupervisorError("invalid semantic checkers mapping")
    normalized: dict[str, str] = {}
    for checker_id, version in checkers.items():
        try:
            validate_semantic_contract({"checker_id": checker_id, "checker_version": version, "inputs": {}})
        except ValueError as exc:
            raise SupervisorError(str(exc)) from exc
        if checker_id not in APPROVED_DETERMINISTIC_CHECKERS:
            raise SupervisorError(f"semantic checker {checker_id!r} is not in reviewed deterministic allowlist")
        normalized[checker_id] = version
    with _write(path) as db:
        old = {
            row[0]: row[1]
            for row in db.execute(
                "SELECT checker_id, checker_version FROM semantic_checkers WHERE project_id=?",
                (project_id,),
            ).fetchall()
        }
        if old:
            if old != normalized:
                raise SupervisorError("semantic checkers already pinned; separate reviewed migration required")
            return
        for checker_id, version in normalized.items():
            db.execute(
                "INSERT INTO semantic_checkers(project_id, checker_id, checker_version) VALUES (?, ?, ?)",
                (project_id, checker_id, version),
            )


def _verification_context(db, task_id, attempt, role):
    if _is_attempt_revoked(db, task_id, attempt):
        raise SupervisorError("revoked attempt cannot enter evaluation")
    row = db.execute(
        """SELECT project_id, status, attempt_count, payload_json, payload_sha256
           FROM tasks WHERE task_id=?""", (task_id,),
    ).fetchone()
    if row is None or row[1] != "awaiting_evaluation" or row[2] != attempt:
        raise SupervisorError("CI verification requires current awaiting-evaluation attempt")
    project_id, _, _, payload_json, payload_digest = row
    if hashlib.sha256(payload_json.encode("utf-8")).hexdigest() != payload_digest:
        raise SupervisorError("task payload digest mismatch")
    pinned = db.execute(
        "SELECT repository, workflow_id, workflow_blob_sha FROM ci_policies WHERE project_id=?",
        (project_id,),
    ).fetchone()
    if pinned is None:
        raise SupervisorError("locally reviewed CI policy not configured")
    policy = Policy(*pinned)
    payload = json.loads(payload_json)
    if not isinstance(payload, dict) or ("repository" in payload and payload["repository"] != policy.repository):
        raise SupervisorError("task repository differs from pinned policy")
    submission = db.execute(
        """SELECT candidate_commit, evidence_json, evidence_sha256
           FROM iteration_submissions WHERE task_id=? AND attempt=?""", (task_id, attempt),
    ).fetchone()
    if submission is None:
        raise SupervisorError("missing iteration submission")
    commit, encoded, digest = submission
    if hashlib.sha256(encoded.encode("utf-8")).hexdigest() != digest:
        raise SupervisorError("iteration submission digest mismatch")
    builder_reports = _iteration_reports(json.loads(encoded), attempt, candidate=commit)
    event = "claimed" if role == "builder" else "submitted_for_evaluation"
    observed = db.execute(
        "SELECT created_at FROM events WHERE task_id=? AND event_type=? ORDER BY event_id DESC LIMIT 1",
        (task_id, event),
    ).fetchone()
    if observed is None:
        raise SupervisorError("missing iteration freshness event")
    return policy, commit, digest, builder_reports, observed[0]


def verify_iteration_ci(path: Path | OwnedLedger, *, task_id: str, attempt: int,
                        role: str, run_id: int, now: float | None = None) -> dict:
    """Fetch and persist CI evidence through the trusted local verifier.

    No network request is performed while a SQLite write lock is held.
    This is not an evaluator identity check; only the trusted local supervisor
    may invoke it. The cloud is not allowed to provision policy or this API.
    """
    if (type(attempt) is not int or attempt < 1 or role not in ("builder", "evaluator")
            or type(run_id) is not int or not 0 < run_id < 2**63):
        raise SupervisorError("invalid CI verification request")
    with closing(_connect(path)) as db, db:
        db.execute("BEGIN")
        context = _verification_context(db, task_id, attempt, role)
    policy, commit, submission_digest, builder_reports, not_before = context
    try:
        verified = verify_run(policy, commit=commit, run_id=run_id,
                              task_attempt=attempt, not_before=not_before)
    except EvidenceError as exc:
        raise SupervisorError("CI evidence verification failed") from exc
    reports = _iteration_reports(verified, attempt, candidate=commit)
    if not _both_passed(reports):
        raise SupervisorError("verified CI reports did not both pass")
    if role == "builder" and reports != builder_reports:
        raise SupervisorError("builder reports differ from verified CI evidence")
    _, reports_digest = _canonical(reports, limit=65_536, field="verified CI reports")
    stamp = _stamp(now)
    with _write(path) as db:
        if _verification_context(db, task_id, attempt, role) != context:
            raise SupervisorError("iteration changed during CI verification")
        existing = db.execute(
            """SELECT candidate_commit, repository, run_id, reports_sha256, submission_sha256
               FROM verified_iteration_ci WHERE task_id=? AND attempt=? AND role=?""",
            (task_id, attempt, role),
        ).fetchone()
        expected = (commit, policy.repository, run_id, reports_digest, submission_digest)
        if existing is not None:
            if existing != expected:
                raise SupervisorError("conflicting verified CI evidence for iteration role")
            return verified
        if db.execute(
            "SELECT 1 FROM verified_iteration_ci WHERE repository=? AND run_id=?",
            (policy.repository, run_id),
        ).fetchone():
            raise SupervisorError("CI run already used for a task or role")
        db.execute(
            """INSERT INTO verified_iteration_ci
               (task_id, attempt, role, candidate_commit, repository, run_id,
                reports_sha256, submission_sha256, verified_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (task_id, attempt, role, *expected, stamp),
        )
        _event(db, task_id, "supervisor", "ci_evidence_verified", {
            "attempt": attempt, "role": role, "run_id": run_id,
            "candidate_commit": commit, "reports_sha256": reports_digest,
        }, stamp)
    return verified


def _require_verified_ci(db, task_id, attempt, commit, submission_digest,
                         builder_reports, evaluator_reports):
    for role, reports in (("builder", builder_reports), ("evaluator", evaluator_reports)):
        _, digest = _canonical(reports, limit=65_536, field="verified CI reports")
        row = db.execute(
            """SELECT reports_sha256, submission_sha256, candidate_commit, repository
               FROM verified_iteration_ci WHERE task_id=? AND attempt=? AND role=?""",
            (task_id, attempt, role),
        ).fetchone()
        if row is None or row[:3] != (digest, submission_digest, commit):
            raise SupervisorError("current iteration requires verified CI evidence for both roles")
        policy = _verification_context(db, task_id, attempt, role)[0]
        if row[3] != policy.repository:
            raise SupervisorError("verified CI repository differs from pinned policy")


def _require_bound_result(binding, builder, evaluator, read_result):
    references = []
    for role, evidence in (("Builder", builder), ("Evaluator", evaluator)):
        reference = evidence.get("actual_tool_result")
        if not isinstance(reference, dict):
            raise SupervisorError(f"{role} result reference is required")
        if (type(reference.get("attempt")) is not int
                or any(reference.get(key) != value for key, value in binding._asdict().items())):
            raise SupervisorError(f"{role} result reference binding mismatch")
        digest = reference.get("result_sha256")
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            raise SupervisorError(f"{role} result digest is invalid")
        references.append(digest)
    if read_result is None:
        raise SupervisorError("trusted result reader is required")
    try:
        body = read_result(binding)
    except FileNotFoundError as exc:
        raise SupervisorError("authoritative result body is missing") from exc
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        raise SupervisorError(f"authoritative result could not be verified: {exc}") from exc
    if not isinstance(body, bytes):
        raise SupervisorError("trusted result reader must return bytes")
    digest = hashlib.sha256(body).hexdigest()
    if references[0] != digest:
        raise SupervisorError("Builder result digest differs from authoritative body")
    if references[1] != digest:
        raise SupervisorError("Evaluator result digest differs from authoritative body")
    return body


def evaluate_task(path: Path | OwnedLedger, *, task_id: str, evaluator_id: str,
                  evaluator_workspace_id: str, verdict: str,
                  evidence: dict[str, Any], now: float | None = None,
                  trusted_result_reader: Callable[[ResultBinding], bytes] | None = None,
                  attestation: dict[str, Any] | None = None,
                  semantic_checkers: Mapping[str, Callable[[ResultBinding, bytes, dict], dict]] | None = None) -> dict:
    """Evaluate with an operator-supplied reader when the task binds a body."""
    if (not isinstance(evaluator_id, str) or not _ACTOR_ID.fullmatch(evaluator_id)
            or not isinstance(evaluator_workspace_id, str) or not _ACTOR_ID.fullmatch(evaluator_workspace_id)):
        raise SupervisorError("invalid evaluator identity or workspace")
    if not isinstance(verdict, str) or verdict not in {"passed", "changes_requested", "rejected"}:
        raise SupervisorError("invalid evaluation verdict")
    encoded, digest = _canonical(evidence, limit=65_536, field="evaluation evidence")
    stamp = _stamp(now)
    with _write(path) as db:
        row = db.execute(
            """SELECT status, builder_id, workspace_id, attempt_count, max_attempts,
                      project_id, payload_json, payload_sha256
               FROM tasks WHERE task_id=?""", (task_id,)
        ).fetchone()
        if row is None:
            raise SupervisorError("unknown task_id")
        status, builder_id, builder_workspace, attempts, max_attempts, project, payload_json, payload_digest = row
        if _is_attempt_revoked(db, task_id, attempts):
            raise SupervisorError("revoked attempt cannot enter evaluation")
        if status != "awaiting_evaluation":
            raise SupervisorError("task is not awaiting evaluation")
        if evaluator_id == builder_id or evaluator_workspace_id == builder_workspace:
            raise SupervisorError("Evaluator must be independent of Builder identity and workspace")
        submission = db.execute(
            """SELECT candidate_commit, evidence_json, evidence_sha256
               FROM iteration_submissions WHERE task_id=? AND attempt=?""",
            (task_id, attempts),
        ).fetchone()
        if submission is None:
            # Existing pre-F004 awaiting-evaluation rows are not grandfathered
            # into a pass. An explicit non-pass disposition permits migration.
            if (verdict == "passed" or not isinstance(evidence, dict)
                    or evidence.get("reason") != "LEGACY_MISSING_ITERATION_TESTS"):
                raise SupervisorError("missing iteration submission; no acceptance")
            candidate_commit = None
            builder_evidence = None
            builder_digest = None
        else:
            candidate_commit, builder_json, builder_digest = submission
            if hashlib.sha256(builder_json.encode("utf-8")).hexdigest() != builder_digest:
                raise SupervisorError("iteration submission digest mismatch")
            builder_evidence = json.loads(builder_json)

        gov_row = db.execute(
            "SELECT rules_sha256 FROM governance_policies WHERE project_id=?",
            (project,),
        ).fetchone()
        rules_sha256 = gov_row[0] if gov_row is not None else None
        if verdict == "passed" and rules_sha256 is None:
            raise SupervisorError("governance policy not configured; no acceptance")

        attestation_info = None
        if verdict == "passed" or rules_sha256 is not None:
            if attestation is None:
                raise SupervisorError("evaluator attestation required")
            try:
                key_id, sig_bytes = parse_attestation(attestation)
            except ValueError as exc:
                raise SupervisorError(str(exc)) from exc
            key_row = db.execute(
                """SELECT evaluator_id, public_key FROM evaluator_keys
                   WHERE project_id=? AND key_id=?""",
                (project, key_id),
            ).fetchone()
            if key_row is None or key_row[0] != evaluator_id:
                raise SupervisorError("attestation key is not pinned for this evaluator")
            if db.execute(
                "SELECT 1 FROM evaluator_key_revocations WHERE project_id=? AND key_id=?",
                (project, key_id),
            ).fetchone():
                raise SupervisorError("attestation key revoked")
            try:
                stmt = evaluation_statement(
                    project_id=project,
                    task_id=task_id,
                    attempt=attempts,
                    candidate_commit=candidate_commit,
                    evaluator_id=evaluator_id,
                    evaluator_workspace_id=evaluator_workspace_id,
                    verdict=verdict,
                    evidence_sha256=digest,
                    rules_sha256=rules_sha256,
                )
                verify_attestation(bytes.fromhex(key_row[1]), stmt, sig_bytes)
            except (AttestationError, ValueError) as exc:
                raise SupervisorError(str(exc)) from exc
            stmt_sha256 = hashlib.sha256(stmt).hexdigest()
            if db.execute(
                "SELECT 1 FROM evaluation_attestations WHERE statement_sha256=?",
                (stmt_sha256,),
            ).fetchone():
                raise SupervisorError("attestation replay")
            attestation_info = (stmt_sha256, key_id, sig_bytes.hex())

        arch_digests: dict[str, str] = {}
        if verdict == "passed" and submission is not None:
            try:
                builder_arch = validate_architecture_report(
                    builder_evidence.get("architecture_review"),
                    role="builder",
                    task_id=task_id,
                    attempt=attempts,
                    candidate_commit=candidate_commit,
                    rules_sha256=rules_sha256,
                )
                if (builder_arch["reviewer_id"] != builder_id
                        or builder_arch["workspace_id"] != builder_workspace):
                    raise SupervisorError("builder architecture review identity mismatch")
                evaluator_arch = validate_architecture_report(
                    evidence.get("architecture_review"),
                    role="evaluator",
                    task_id=task_id,
                    attempt=attempts,
                    candidate_commit=candidate_commit,
                    rules_sha256=rules_sha256,
                )
                if (evaluator_arch["reviewer_id"] != evaluator_id
                        or evaluator_arch["workspace_id"] != evaluator_workspace_id):
                    raise SupervisorError("evaluator architecture review identity mismatch")
                if builder_arch["base_commit"] != evaluator_arch["base_commit"]:
                    raise SupervisorError("architecture review base_commit mismatch")
                if not (architecture_passed(builder_arch) and architecture_passed(evaluator_arch)):
                    raise SupervisorError("F005 architecture review did not pass")
            except ValueError as exc:
                raise SupervisorError(str(exc)) from exc
            _, arch_digests["builder_architecture_sha256"] = _canonical(
                builder_arch, limit=65_536, field="builder architecture review",
            )
            _, arch_digests["evaluator_architecture_sha256"] = _canonical(
                evaluator_arch, limit=65_536, field="evaluator architecture review",
            )

        if verdict == "passed" and _has_upstream_invalidation(db, task_id):
            raise SupervisorError("upstream evidence invalidated; no acceptance")
        semantic_verdict_sha256: str | None = None
        if submission is not None:
            builder_reports = _iteration_reports(builder_evidence, attempts,
                                                 candidate=candidate_commit)
            evaluator_reports = _iteration_reports(evidence, attempts, candidate=candidate_commit)
            if verdict == "passed" and not (_both_passed(builder_reports) and _both_passed(evaluator_reports)):
                raise SupervisorError("both test suites must pass for Builder and Evaluator")
            _store_test_runs(db, task_id, attempts, "evaluator", evaluator_reports)
            if verdict == "passed":
                _require_verified_ci(db, task_id, attempts, candidate_commit, builder_digest,
                                     builder_reports, evaluator_reports)
                if hashlib.sha256(payload_json.encode("utf-8")).hexdigest() != payload_digest:
                    raise SupervisorError("task payload digest mismatch")
                payload = json.loads(payload_json)
                has_semantic = isinstance(payload, dict) and "semantic_contract" in payload
                body: bytes | None = None
                if ("actual_tool_result" in builder_evidence
                        or (isinstance(payload, dict) and payload.get("require_actual_tool_result") is True)
                        or has_semantic):
                    binding = ResultBinding(project, task_id, attempts, candidate_commit)
                    body = _require_bound_result(binding, builder_evidence, evidence, trusted_result_reader)
                if has_semantic:
                    try:
                        contract = validate_semantic_contract(payload["semantic_contract"])
                    except ValueError as exc:
                        raise SupervisorError(str(exc)) from exc
                    if contract["checker_id"] not in APPROVED_DETERMINISTIC_CHECKERS:
                        raise SupervisorError("semantic checker is not in reviewed deterministic allowlist")
                    pinned_checker = db.execute(
                        "SELECT checker_version FROM semantic_checkers WHERE project_id=? AND checker_id=?",
                        (project, contract["checker_id"]),
                    ).fetchone()
                    if pinned_checker is None or pinned_checker[0] != contract["checker_version"]:
                        raise SupervisorError("semantic checker not pinned")
                    checker = semantic_checkers.get(contract["checker_id"]) if semantic_checkers is not None else None
                    if checker is None:
                        raise SupervisorError("semantic checker unavailable; acceptance blocked")
                    assert body is not None
                    try:
                        raw_semantic = checker(binding, body, contract)
                    except Exception as exc:
                        raise SupervisorError("semantic checker unavailable; acceptance blocked") from exc
                    try:
                        semantic_verdict = validate_semantic_verdict(
                            raw_semantic,
                            contract=contract,
                            project_id=project,
                            task_id=task_id,
                            attempt=attempts,
                            candidate_commit=candidate_commit,
                            result_sha256=hashlib.sha256(body).hexdigest(),
                        )
                    except ValueError as exc:
                        raise SupervisorError(str(exc)) from exc
                    if semantic_verdict["verdict"] == "mismatch":
                        raise SupervisorError("semantic mismatch; no acceptance")
                    if not semantic_passed(semantic_verdict):
                        raise SupervisorError("semantic checker unavailable; acceptance blocked")
                    _, semantic_verdict_sha256 = _canonical(
                        semantic_verdict, limit=65_536, field="semantic verdict",
                    )
        if attestation_info is not None:
            stmt_sha256, key_id, sig_hex = attestation_info
            db.execute(
                """INSERT INTO evaluation_attestations(statement_sha256, task_id, attempt,
                   evaluator_id, key_id, signature, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (stmt_sha256, task_id, attempts, evaluator_id, key_id, sig_hex, stamp),
            )
        db.execute(
            """INSERT INTO evaluations(task_id, evaluator_id, evaluator_workspace_id,
               verdict, evidence_json, evidence_sha256, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (task_id, evaluator_id, evaluator_workspace_id, verdict, encoded, digest, stamp),
        )
        if verdict == "passed":
            new_status = "completed"
            error_code = None
        elif verdict == "rejected" or attempts >= max_attempts:
            new_status = "failed"
            error_code = "EVALUATION_REJECTED"
        elif _has_upstream_invalidation(db, task_id):
            new_status = "blocked"
            error_code = "UPSTREAM_EVIDENCE_INVALIDATED"
        else:
            new_status = "ready"
            error_code = "EVALUATION_CHANGES_REQUESTED"
        db.execute(
            """UPDATE tasks SET status=?, builder_id=NULL, workspace_id=NULL,
               lease_until=NULL, last_error_code=?, updated_at=? WHERE task_id=?""",
            (new_status, error_code, stamp, task_id),
        )
        event_details: dict[str, Any] = {
            "verdict": verdict, "evidence_sha256": digest, "new_status": new_status,
            "attempt": attempts, "candidate_commit": candidate_commit,
        }
        if attestation_info is not None:
            event_details["attestation_statement_sha256"] = attestation_info[0]
        if semantic_verdict_sha256 is not None:
            event_details["semantic_verdict_sha256"] = semantic_verdict_sha256
        event_details.update(arch_digests)
        _event(db, task_id, evaluator_id, "evaluated", event_details, stamp)
        _refresh_readiness(db, stamp)
    return get_task(path, task_id)


def reconcile_interrupted(path: Path | OwnedLedger, *, task_id: str, decision: str,
                          actor_id: str, now: float | None = None) -> dict:
    if decision not in {"resume", "fail", "cancel"}:
        raise SupervisorError("invalid reconciliation decision")
    if not _ACTOR_ID.fullmatch(actor_id) or actor_id in {"supervisor", "builder", "evaluator"}:
        raise SupervisorError("reconciliation requires an external approver")
    stamp = _stamp(now)
    with _write(path) as db:
        row = db.execute(
            "SELECT status, attempt_count, max_attempts FROM tasks WHERE task_id=?", (task_id,)
        ).fetchone()
        if row is None:
            raise SupervisorError("unknown task_id")
        if row[0] != "interrupted":
            raise SupervisorError("task is not interrupted")
        if decision == "resume" and row[1] >= row[2]:
            raise SupervisorError("task has exhausted its attempt limit")
        new_status = {"resume": "queued", "fail": "failed", "cancel": "cancelled"}[decision]
        db.execute(
            """UPDATE tasks SET status=?, last_error_code=NULL, updated_at=?
               WHERE task_id=?""",
            (new_status, stamp, task_id),
        )
        _event(db, task_id, actor_id, "reconciled", {"decision": decision}, stamp)
        _refresh_readiness(db, stamp)
    return get_task(path, task_id)


def cancel_task(path: Path | OwnedLedger, *, task_id: str, actor_id: str,
                now: float | None = None, expected_running_attempt: int | None = None) -> dict:
    """Cancel from trusted local control. Pin active attempts with fenced executors."""
    stamp = _stamp(now)
    if not _ACTOR_ID.fullmatch(actor_id):
        raise SupervisorError("invalid actor_id")
    with _write(path) as db:
        row = db.execute("SELECT status, attempt_count FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            raise SupervisorError("unknown task_id")
        if expected_running_attempt is not None:
            if type(expected_running_attempt) is not int or expected_running_attempt < 1:
                raise SupervisorError("invalid running attempt")
            if row != ("running", expected_running_attempt):
                raise SupervisorError("running attempt changed before cancellation")
        elif row[0] not in {"waiting_approval", "queued", "ready", "interrupted"}:
            raise SupervisorError("task cannot be cancelled in its current state")
        db.execute(
            """UPDATE tasks SET status='cancelled', updated_at=?, builder_id=NULL,
               workspace_id=NULL, lease_until=NULL WHERE task_id=?""",
            (stamp, task_id),
        )
        details = {} if expected_running_attempt is None else {"attempt": expected_running_attempt}
        _event(db, task_id, actor_id, "cancelled", details, stamp)
        _refresh_readiness(db, stamp)
    return get_task(path, task_id)


def _invalidate_completed(db: sqlite3.Connection, task_id: str, attempt: int,
                          reason_code: str, evidence_ref: str, actor_id: str,
                          stamp: float) -> dict:
    existing = db.execute(
        """SELECT invalidation_id, task_id, attempt, reason_code, evidence_ref, actor_id, created_at
           FROM evidence_invalidations
           WHERE task_id=? AND attempt=? AND reason_code=? AND evidence_ref=?""",
        (task_id, attempt, reason_code, evidence_ref),
    ).fetchone()
    if existing is not None:
        keys = ("invalidation_id", "task_id", "attempt", "reason_code", "evidence_ref", "actor_id", "created_at")
        return dict(zip(keys, existing))
    cur = db.execute(
        """INSERT INTO evidence_invalidations(task_id, attempt, reason_code, evidence_ref, actor_id, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (task_id, attempt, reason_code, evidence_ref, actor_id, stamp),
    )
    invalidation_id = cur.lastrowid
    _event(db, task_id, actor_id, "evidence_invalidated", {
        "invalidation_id": invalidation_id,
        "attempt": attempt,
        "reason_code": reason_code,
        "evidence_ref": evidence_ref,
    }, stamp)
    for downstream_id in _downstream_tasks(db, task_id):
        d_row = db.execute("SELECT status FROM tasks WHERE task_id=?", (downstream_id,)).fetchone()
        if d_row is None:
            continue
        d_status = d_row[0]
        if d_status in {"queued", "ready", "waiting_approval"}:
            db.execute(
                "UPDATE tasks SET status='blocked', last_error_code='UPSTREAM_EVIDENCE_INVALIDATED', updated_at=? WHERE task_id=?",
                (stamp, downstream_id),
            )
            _event(db, downstream_id, actor_id, "upstream_evidence_invalidated", {
                "upstream_task_id": task_id,
                "invalidation_id": invalidation_id,
                "reason_code": reason_code,
                "new_status": "blocked",
            }, stamp)
        elif d_status in {"running", "awaiting_evaluation", "completed"}:
            _event(db, downstream_id, actor_id, "upstream_evidence_invalidated", {
                "upstream_task_id": task_id,
                "invalidation_id": invalidation_id,
                "reason_code": reason_code,
                "new_status": d_status,
            }, stamp)
    return {
        "invalidation_id": invalidation_id,
        "task_id": task_id,
        "attempt": attempt,
        "reason_code": reason_code,
        "evidence_ref": evidence_ref,
        "actor_id": actor_id,
        "created_at": stamp,
    }


def invalidate_evidence(path: Path | OwnedLedger, *, task_id: str, reason_code: str,
                        evidence_ref: str, actor_id: str, now: float | None = None) -> dict:
    """Trusted local provisioning only. Records append-only invalidation; actor is not authenticated."""
    if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
        raise SupervisorError("invalid task_id")
    if not isinstance(reason_code, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{2,63}", reason_code):
        raise SupervisorError("invalid invalidation reason_code")
    if not isinstance(evidence_ref, str) or not evidence_ref.strip() or len(evidence_ref) > 300:
        raise SupervisorError("invalid evidence_ref")
    if (not isinstance(actor_id, str) or not _ACTOR_ID.fullmatch(actor_id)
            or actor_id in {"supervisor", "builder", "evaluator"}):
        raise SupervisorError("invalid actor_id")
    stamp = _stamp(now)
    with _write(path) as db:
        row = db.execute("SELECT status, attempt_count FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            raise SupervisorError("unknown task_id")
        status, attempt = row
        if status != "completed":
            raise SupervisorError("only completed tasks can have evidence invalidated")
        return _invalidate_completed(db, task_id, attempt, reason_code, evidence_ref, actor_id, stamp)


def revoke_evaluator_key(path: Path | OwnedLedger, *, project_id: str, key_id: str,
                         reason_code: str, actor_id: str,
                         invalidate_signed_completions: bool,
                         now: float | None = None) -> dict:
    """Trusted local provisioning only. Revoke a pinned Evaluator key and optionally invalidate its completions."""
    if not isinstance(project_id, str) or not _PROJECT_ID.fullmatch(project_id):
        raise SupervisorError("invalid project_id")
    if not isinstance(key_id, str) or not _ACTOR_ID.fullmatch(key_id):
        raise SupervisorError("invalid evaluator key_id")
    if not isinstance(reason_code, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{2,63}", reason_code):
        raise SupervisorError("invalid revocation reason_code")
    if (not isinstance(actor_id, str) or not _ACTOR_ID.fullmatch(actor_id)
            or actor_id in {"supervisor", "builder", "evaluator"}):
        raise SupervisorError("invalid actor_id")
    if type(invalidate_signed_completions) is not bool:
        raise SupervisorError("invalidate_signed_completions must be boolean")
    stamp = _stamp(now)
    invalidated_task_ids: list[str] = []
    with _write(path) as db:
        if not db.execute(
            "SELECT 1 FROM evaluator_keys WHERE project_id=? AND key_id=?",
            (project_id, key_id),
        ).fetchone():
            raise SupervisorError("unknown evaluator key_id")
        existing = db.execute(
            "SELECT reason_code, actor_id, revoked_at FROM evaluator_key_revocations WHERE project_id=? AND key_id=?",
            (project_id, key_id),
        ).fetchone()
        if existing is not None:
            if existing[0] != reason_code:
                raise SupervisorError("evaluator key already revoked")
            out_actor, out_revoked_at = existing[1], existing[2]
        else:
            db.execute(
                """INSERT INTO evaluator_key_revocations(project_id, key_id, reason_code, actor_id, revoked_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (project_id, key_id, reason_code, actor_id, stamp),
            )
            out_actor, out_revoked_at = actor_id, stamp
        if invalidate_signed_completions:
            rows = db.execute(
                """SELECT DISTINCT t.task_id, t.attempt_count
                   FROM evaluation_attestations ea
                   JOIN tasks t ON t.task_id = ea.task_id AND ea.attempt = t.attempt_count
                   WHERE t.project_id=? AND ea.key_id=? AND t.status='completed'
                   ORDER BY t.task_id""",
                (project_id, key_id),
            ).fetchall()
            evidence_ref = f"key:{project_id}/{key_id}"
            for task_id, attempt in rows:
                _invalidate_completed(
                    db, task_id, attempt, "EVALUATOR_KEY_REVOKED", evidence_ref, actor_id, stamp,
                )
                invalidated_task_ids.append(task_id)
    return {
        "project_id": project_id,
        "key_id": key_id,
        "reason_code": reason_code,
        "actor_id": out_actor,
        "revoked_at": out_revoked_at,
        "invalidated_task_ids": invalidated_task_ids,
    }


def rotate_evaluator_key(path: Path | OwnedLedger, *, project_id: str, new_key_id: str,
                         evaluator_id: str, public_key: str, actor_id: str,
                         now: float | None = None) -> dict:
    """Trusted local provisioning only. Add a new Evaluator key for an already-pinned project."""
    if not isinstance(project_id, str) or not _PROJECT_ID.fullmatch(project_id):
        raise SupervisorError("invalid project_id")
    if not isinstance(new_key_id, str) or not _ACTOR_ID.fullmatch(new_key_id):
        raise SupervisorError("invalid evaluator key_id")
    if (not isinstance(evaluator_id, str) or not _ACTOR_ID.fullmatch(evaluator_id)
            or not isinstance(public_key, str) or not _SHA256.fullmatch(public_key)):
        raise SupervisorError("invalid evaluator identity or public key")
    if (not isinstance(actor_id, str) or not _ACTOR_ID.fullmatch(actor_id)
            or actor_id in {"supervisor", "builder", "evaluator"}):
        raise SupervisorError("invalid actor_id")
    stamp = _stamp(now)
    with _write(path) as db:
        if not db.execute(
            "SELECT 1 FROM governance_policies WHERE project_id=?",
            (project_id,),
        ).fetchone():
            raise SupervisorError("governance policy not configured")
        if db.execute(
            "SELECT 1 FROM evaluator_keys WHERE project_id=? AND key_id=?",
            (project_id, new_key_id),
        ).fetchone():
            raise SupervisorError("evaluator key_id already exists")
        if db.execute(
            "SELECT 1 FROM evaluator_keys WHERE project_id=? AND public_key=?",
            (project_id, public_key),
        ).fetchone():
            raise SupervisorError("evaluator public key already registered or revoked")
        active_count = db.execute(
            """SELECT COUNT(*) FROM evaluator_keys ek
               WHERE ek.project_id=?
                 AND NOT EXISTS (
                     SELECT 1 FROM evaluator_key_revocations r
                     WHERE r.project_id=ek.project_id AND r.key_id=ek.key_id
                 )""",
            (project_id,),
        ).fetchone()[0]
        if active_count >= 10:
            raise SupervisorError("maximum active evaluator keys reached")
        db.execute(
            """INSERT INTO evaluator_keys(project_id, key_id, evaluator_id, public_key)
               VALUES (?, ?, ?, ?)""",
            (project_id, new_key_id, evaluator_id, public_key),
        )
    return {
        "project_id": project_id,
        "key_id": new_key_id,
        "evaluator_id": evaluator_id,
        "public_key": public_key,
        "actor_id": actor_id,
        "rotated_at": stamp,
    }


def revoke_attempt(path: Path | OwnedLedger, *, task_id: str, expected_attempt: int,
                   reason_code: str, actor_id: str, now: float | None = None) -> dict:
    """Trusted local control only. Revoke an active running/awaiting_evaluation attempt mid-run."""
    if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
        raise SupervisorError("invalid task_id")
    if type(expected_attempt) is not int or expected_attempt < 1:
        raise SupervisorError("invalid expected_attempt")
    if not isinstance(reason_code, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{2,63}", reason_code):
        raise SupervisorError("invalid revocation reason_code")
    if (not isinstance(actor_id, str) or not _ACTOR_ID.fullmatch(actor_id)
            or actor_id in {"supervisor", "builder", "evaluator"}):
        raise SupervisorError("invalid actor_id")
    stamp = _stamp(now)
    with _write(path) as db:
        row = db.execute(
            "SELECT status, attempt_count, builder_id, workspace_id FROM tasks WHERE task_id=?",
            (task_id,),
        ).fetchone()
        if row is None:
            raise SupervisorError("unknown task_id")
        existing = db.execute(
            """SELECT builder_id, workspace_id, reason_code, actor_id, revoked_at
               FROM attempt_revocations WHERE task_id=? AND attempt=?""",
            (task_id, expected_attempt),
        ).fetchone()
        if existing is not None:
            if existing[2] != reason_code:
                raise SupervisorError("attempt already revoked")
            return {
                "task_id": task_id,
                "attempt": expected_attempt,
                "builder_id": existing[0],
                "workspace_id": existing[1],
                "reason_code": existing[2],
                "actor_id": existing[3],
                "revoked_at": existing[4],
            }
        status, attempt_count, builder_id, workspace_id = row
        if (attempt_count != expected_attempt or status not in {"running", "awaiting_evaluation"}
                or not isinstance(builder_id, str) or not builder_id
                or not isinstance(workspace_id, str) or not workspace_id):
            raise SupervisorError("task attempt is not active")
        db.execute(
            """INSERT INTO attempt_revocations
               (task_id, attempt, builder_id, workspace_id, reason_code, actor_id, revoked_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (task_id, expected_attempt, builder_id, workspace_id, reason_code, actor_id, stamp),
        )
        db.execute(
            """UPDATE tasks SET status='interrupted', builder_id=NULL, workspace_id=NULL,
               lease_until=NULL, last_error_code='ATTEMPT_REVOKED', updated_at=?
               WHERE task_id=?""",
            (stamp, task_id),
        )
        _event(db, task_id, actor_id, "attempt_revoked", {
            "attempt": expected_attempt,
            "builder_id": builder_id,
            "workspace_id": workspace_id,
            "reason_code": reason_code,
            "previous_status": status,
        }, stamp)
        _refresh_readiness(db, stamp)
    return {
        "task_id": task_id,
        "attempt": expected_attempt,
        "builder_id": builder_id,
        "workspace_id": workspace_id,
        "reason_code": reason_code,
        "actor_id": actor_id,
        "revoked_at": stamp,
    }


def check_attempt_active(path: Path | OwnedLedger, *, task_id: str, attempt: int,
                         builder_id: str, workspace_id: str, now: float | None = None) -> dict:
    """Verify an active running attempt lease at stage boundaries (fail closed if revoked)."""
    if not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id):
        raise SupervisorError("invalid task_id")
    if type(attempt) is not int or attempt < 1:
        raise SupervisorError("invalid attempt")
    if not isinstance(builder_id, str) or not _ACTOR_ID.fullmatch(builder_id):
        raise SupervisorError("invalid builder_id")
    if not isinstance(workspace_id, str) or not _ACTOR_ID.fullmatch(workspace_id):
        raise SupervisorError("invalid workspace_id")
    stamp = _stamp(now)
    with closing(_connect(path)) as db:
        if db.execute("SELECT 1 FROM tasks WHERE task_id=?", (task_id,)).fetchone() is None:
            raise SupervisorError("unknown task_id")
        if _is_attempt_revoked(db, task_id, attempt):
            raise SupervisorError("attempt lease revoked")
        row = db.execute(
            """SELECT status, attempt_count, builder_id, workspace_id, lease_until
               FROM tasks WHERE task_id=?""",
            (task_id,),
        ).fetchone()
        if (row is None or row[0] != "running" or row[1] != attempt
                or row[2] != builder_id or row[3] != workspace_id
                or row[4] is None or row[4] <= stamp):
            raise SupervisorError("attempt lease is inactive or expired")
        return {
            "task_id": task_id,
            "attempt": attempt,
            "builder_id": builder_id,
            "workspace_id": workspace_id,
            "lease_until": row[4],
        }


def get_task(path: Path | OwnedLedger, task_id: str, *, include_payload: bool = False,
             read_only: bool = False, exclusive_project_task: bool = False) -> dict | None:
    connection = (sqlite3.connect(_storage_path(path).absolute().as_uri() + "?mode=ro", uri=True)
                  if read_only else _connect(path))
    with closing(connection) as db:
        if exclusive_project_task:
            db.execute("BEGIN")
        row = db.execute(
            """SELECT task_id, project_id, kind, title, objective, acceptance_json,
               constraints_json, payload_json, payload_sha256, required_capabilities_json,
               priority, requires_approval, approved_by, status, builder_id,
               workspace_id, lease_until, attempt_count, max_attempts,
               checkpoint_json, checkpoint_sha256, last_error_code, created_at, updated_at
               FROM tasks WHERE task_id=?""", (task_id,)
        ).fetchone()
        if row is not None and exclusive_project_task:
            _check_exclusive_project_task(db, row[1], task_id)
        invalidations = (
            [
                dict(zip(
                    ("invalidation_id", "task_id", "attempt", "reason_code", "evidence_ref", "actor_id", "created_at"),
                    inv,
                ))
                for inv in db.execute(
                    """SELECT invalidation_id, task_id, attempt, reason_code, evidence_ref, actor_id, created_at
                       FROM evidence_invalidations WHERE task_id=? ORDER BY invalidation_id""",
                    (task_id,),
                ).fetchall()
            ]
            if row is not None and row[13] == "completed"
            else None
        )
    if row is None:
        return None
    keys = ("task_id", "project_id", "kind", "title", "objective",
            "acceptance_criteria", "constraints", "payload", "payload_sha256",
            "required_capabilities", "priority", "requires_approval", "approved_by",
            "status", "builder_id", "workspace_id", "lease_until", "attempt_count",
            "max_attempts", "checkpoint", "checkpoint_sha256", "last_error_code",
            "created_at", "updated_at")
    values = list(row)
    for index in (5, 6, 7, 9, 19):
        values[index] = json.loads(values[index]) if values[index] is not None else None
    result = dict(zip(keys, values))
    if invalidations is not None:
        result["evidence_invalidations"] = invalidations
    if not include_payload:
        result.pop("payload", None)
    else:
        raw = json.dumps(result["payload"], ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
        if hashlib.sha256(raw).hexdigest() != result["payload_sha256"]:
            raise SupervisorError("stored task payload digest mismatch")
    return result


def list_tasks(path: Path | OwnedLedger, *, project_id: str | None = None,
               statuses: list[str] | None = None, limit: int = 100) -> list[dict]:
    if type(limit) is not int or not 1 <= limit <= 500:
        raise SupervisorError("limit out of range")
    if project_id is not None and not _PROJECT_ID.fullmatch(project_id):
        raise SupervisorError("invalid project_id")
    if statuses is not None and (not isinstance(statuses, list)
            or any(status not in _STATES for status in statuses)):
        raise SupervisorError("invalid status filter")
    clauses, params = [], []
    if project_id:
        clauses.append("project_id=?")
        params.append(project_id)
    if statuses:
        clauses.append("status IN (" + ",".join("?" for _ in statuses) + ")")
        params.extend(statuses)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    with closing(_connect(path)) as db:
        rows = db.execute(
            "SELECT task_id FROM tasks" + where
            + " ORDER BY priority DESC, created_at, task_id LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [get_task(path, row[0]) for row in rows]


def task_events(path: Path | OwnedLedger, task_id: str) -> list[dict]:
    with closing(_connect(path)) as db:
        rows = db.execute(
            """SELECT event_id, actor_id, event_type, details_json,
               details_sha256, created_at FROM events WHERE task_id=? ORDER BY event_id""",
            (task_id,),
        ).fetchall()
    result = []
    for row in rows:
        details = json.loads(row[3])
        _, digest = _canonical(details, limit=16_384, field="event details")
        if digest != row[4]:
            raise SupervisorError("event integrity check failed")
        result.append({
            "event_id": row[0], "actor_id": row[1], "event_type": row[2],
            "details": details, "details_sha256": row[4], "created_at": row[5],
        })
    return result
