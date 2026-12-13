"""Project-agnostic F006 Control Tower read-model projection."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any, Protocol

from f006_export.envelope import (
    DELIVERY,
    ID,
    LIFECYCLE,
    PHASES,
    Registration,
    canonical,
    decode,
    digest,
    InvalidEvent,
    matches,
    number,
    timestamp,
    validate,
)
from f006_export.journal import RepairAuthority, Unavailable, read_originals


DEFAULT_WORKER_FRESHNESS_THRESHOLD_SECONDS = 180
DEFAULT_PROGRESS_STAGNATION_THRESHOLD_SECONDS = 900

_SENSITIVE_PATTERNS = (
    re.compile(r"(?:^|[\s'\"=:])(?:/Us" + r"ers/|/home/|/var/|/tmp/|/etc/|C:\\\\)", re.IGNORECASE),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{10,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{10,}\b"),
    re.compile(r"\bsk-" + r"[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._-]{8,}\b", re.IGNORECASE),
    re.compile(r"\b(?:token|secret|password|api_key|pat)\s*[:=]\s*\S+", re.IGNORECASE),
)
_PROMPT_KEYS = frozenset({"prompt", "raw_prompt", "system_prompt", "messages", "raw_log", "raw_logs"})
_GATE_STATUSES = frozenset({"passed", "failed", "blocked", "not_applicable", "missing"})
_GATE_ROLES = frozenset({"builder", "evaluator", "ci", "human"})
_VERDICTS = frozenset({"passed", "changes_requested", "rejected"})


class UnauthorizedError(PermissionError):
    """Raised when a principal or project scope is not authorized."""


AccessDeniedError = UnauthorizedError


def _parse_utc(value: str) -> datetime:
    if not timestamp(value):
        raise ValueError(f"invalid UTC timestamp: {value!r}")
    return datetime.fromisoformat(value[:-1]).replace(tzinfo=timezone.utc)


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def contains_sensitive_data(value: Any) -> bool:
    """Return True if a value contains local paths, tokens/PATs, or raw prompt keys."""
    if isinstance(value, str):
        return any(pattern.search(value) for pattern in _SENSITIVE_PATTERNS)
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str) and k.lower() in _PROMPT_KEYS:
                return True
            if contains_sensitive_data(k) or contains_sensitive_data(v):
                return True
    if isinstance(value, (list, tuple)):
        return any(contains_sensitive_data(item) for item in value)
    return False


def redact_text(value: str) -> str:
    """Redact local paths and token/secret patterns from safe summary text."""
    result = value
    for pattern in _SENSITIVE_PATTERNS:
        result = pattern.sub("[REDACTED]", result)
    return result


def compute_freshness(
    *,
    now_utc: str,
    occurred_at: str | None = None,
    heartbeat_at: str | None = None,
    raw_freshness: str | None = None,
    threshold_seconds: int = DEFAULT_WORKER_FRESHNESS_THRESHOLD_SECONDS,
    read_error: str | None = None,
    has_active_observation: bool = True,
) -> dict[str, Any]:
    """Compute canonical freshness (§7) with explicit stale/skew/unobserved/unavailable rules."""
    if threshold_seconds < 1:
        raise ValueError("threshold_seconds must be >= 1")
    now_dt = _parse_utc(now_utc)
    as_of = heartbeat_at or occurred_at
    age_seconds: int | None = None
    if as_of is not None:
        age_seconds = int((now_dt - _parse_utc(as_of)).total_seconds())

    if read_error is not None:
        cache_freshness = "unobserved"
        cache_skew = False
        if heartbeat_at is not None and age_seconds is not None:
            if age_seconds < 0:
                cache_freshness = "stale"
                cache_skew = True
            elif age_seconds < threshold_seconds:
                cache_freshness = "fresh"
            else:
                cache_freshness = "stale"
        elif raw_freshness == "stale":
            cache_freshness = "stale"
        elif raw_freshness == "clock_anomaly":
            cache_freshness = "stale"
            cache_skew = True
        return {
            "freshness": "unavailable",
            "clock_skew": cache_skew,
            "as_of": as_of,
            "age_seconds": age_seconds,
            "cache_freshness": cache_freshness,
            "read_error": read_error,
            "threshold_seconds": threshold_seconds,
        }

    if not has_active_observation:
        return {
            "freshness": "unobserved",
            "clock_skew": False,
            "as_of": as_of,
            "age_seconds": age_seconds,
            "cache_freshness": None,
            "read_error": None,
            "threshold_seconds": threshold_seconds,
        }

    if heartbeat_at is None:
        if raw_freshness == "stale":
            return {
                "freshness": "stale",
                "clock_skew": False,
                "as_of": occurred_at,
                "age_seconds": int((now_dt - _parse_utc(occurred_at)).total_seconds()) if occurred_at else None,
                "cache_freshness": None,
                "read_error": None,
                "threshold_seconds": threshold_seconds,
            }
        if raw_freshness == "clock_anomaly":
            return {
                "freshness": "stale",
                "clock_skew": True,
                "as_of": occurred_at,
                "age_seconds": int((now_dt - _parse_utc(occurred_at)).total_seconds()) if occurred_at else None,
                "cache_freshness": None,
                "read_error": None,
                "threshold_seconds": threshold_seconds,
            }
        return {
            "freshness": "unobserved",
            "clock_skew": False,
            "as_of": occurred_at,
            "age_seconds": int((now_dt - _parse_utc(occurred_at)).total_seconds()) if occurred_at else None,
            "cache_freshness": None,
            "read_error": None,
            "threshold_seconds": threshold_seconds,
        }

    assert age_seconds is not None
    if age_seconds < 0:
        return {
            "freshness": "stale",
            "clock_skew": True,
            "as_of": heartbeat_at,
            "age_seconds": age_seconds,
            "cache_freshness": None,
            "read_error": None,
            "threshold_seconds": threshold_seconds,
        }
    if age_seconds < threshold_seconds:
        return {
            "freshness": "fresh",
            "clock_skew": False,
            "as_of": heartbeat_at,
            "age_seconds": age_seconds,
            "cache_freshness": None,
            "read_error": None,
            "threshold_seconds": threshold_seconds,
        }
    return {
        "freshness": "stale",
        "clock_skew": False,
        "as_of": heartbeat_at,
        "age_seconds": age_seconds,
        "cache_freshness": None,
        "read_error": None,
        "threshold_seconds": threshold_seconds,
    }


@dataclass(frozen=True)
class Principal:
    principal_id: str
    allowed_projects: frozenset[str]
    complete_streams: frozenset[str] = frozenset()
    device_wide: bool = False


@dataclass(frozen=True)
class ProjectConfig:
    project_id: str
    name: str
    repo_allowlist: tuple[str, ...] = ()
    branch_allowlist: tuple[str, ...] = ()
    stages: frozenset[str] = frozenset()
    worker_freshness_threshold_seconds: int = DEFAULT_WORKER_FRESHNESS_THRESHOLD_SECONDS
    progress_stagnation_threshold_seconds: int = DEFAULT_PROGRESS_STAGNATION_THRESHOLD_SECONDS


@dataclass(frozen=True)
class MilestoneSpec:
    milestone_id: str
    weight: int
    completed: bool = False
    evidence_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class TaskMetadata:
    project_id: str
    task_id: str
    objective: str = ""
    acceptance_criteria: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    approvals_pending: tuple[str, ...] = ()
    blockers: tuple[str, ...] = ()
    stage_blocked: bool = False
    builder_id: str | None = None
    workspace_label: str | None = None
    milestones: tuple[MilestoneSpec, ...] = ()
    milestones_predeclared: bool = False
    evaluation_verdict: str | None = None


@dataclass(frozen=True)
class DeliveryRecord:
    project_id: str
    message_id: str
    state: str
    task_id: str | None = None
    attempt: int | None = None
    destination_class: str = "unknown"
    receipt_source: str = "F002"
    reconciliation_status: str = "none"
    occurred_at: str | None = None
    observed_at: str | None = None


@dataclass(frozen=True)
class EvidenceRecord:
    project_id: str
    ref_id: str
    digest: str
    subject_task_id: str
    subject_attempt: int
    candidate_commit: str | None
    kind: str
    verified: bool
    summary: str = ""


@dataclass(frozen=True)
class QualityGateRecord:
    project_id: str
    task_id: str
    attempt: int
    candidate_commit: str
    role: str
    gate_kind: str
    status: str
    provenance_verified: bool
    reviewer_id: str
    report_ref: str | None = None
    report_digest: str | None = None
    timestamp: str | None = None
    passed_count: int = 0
    failed_count: int = 0
    skipped_count: int = 0
    skip_reasons: tuple[str, ...] = ()
    coverage_pct: float | None = None


@dataclass(frozen=True)
class QuarantineRecord:
    reason: str
    recorded_at: str
    stream_id: str | None = None
    sequence: int | None = None
    event_id: str | None = None
    project_id: str | None = None


@dataclass(frozen=True)
class IngestResult:
    status: str  # "accepted" | "replayed" | "quarantined" | "rejected"
    reason: str | None = None
    event_id: str | None = None
    stream_id: str | None = None
    sequence: int | None = None


@dataclass(frozen=True)
class WorkerReadFailure:
    project_id: str
    worker_id: str
    error_category: str
    failed_at: str


@dataclass(frozen=True)
class WatchdogSessionRegistration:
    device_id: str
    system: str
    publisher: str
    session_id: str
    epoch: int
    stream_id: str
    allowed_scopes: frozenset[str]
    worker_ids: frozenset[str]

    def canonical_bytes(self) -> bytes:
        return canonical({
            "allowed_scopes": sorted(self.allowed_scopes),
            "device_id": self.device_id,
            "epoch": self.epoch,
            "publisher": self.publisher,
            "session_id": self.session_id,
            "stream_id": self.stream_id,
            "system": self.system,
            "worker_ids": sorted(self.worker_ids),
        })


@dataclass(frozen=True)
class WatchdogCheckpoint:
    device_id: str
    system: str
    active_epoch: int
    history_digest: str


class CheckpointAuthorityProtocol(Protocol):
    def get_checkpoint(self, device_id: str, system: str) -> WatchdogCheckpoint | None:
        ...

    def commit_checkpoint(self, device_id: str, system: str, expected_epoch: int, checkpoint: WatchdogCheckpoint) -> None:
        ...


class WatchdogEpochAuthority:
    """In-memory / external checkpoint recovery authority (§6.4)."""

    def __init__(self) -> None:
        self._checkpoints: dict[tuple[str, str], WatchdogCheckpoint] = {}
        self.available: bool = True
        self.error_category: str = "unavailable"

    def set_unavailable(self, unavailable: bool = True, category: str = "corrupt") -> None:
        self.available = not unavailable
        self.error_category = category

    def get_checkpoint(self, device_id: str, system: str) -> WatchdogCheckpoint | None:
        if not self.available:
            raise Unavailable(self.error_category)
        return self._checkpoints.get((device_id, system))

    def commit_checkpoint(
        self,
        device_id: str,
        system: str,
        expected_epoch: int,
        checkpoint: WatchdogCheckpoint,
    ) -> None:
        if not self.available:
            raise Unavailable(self.error_category)
        key = (device_id, system)
        current = self._checkpoints.get(key)
        current_epoch = 0 if current is None else current.active_epoch
        if current_epoch != expected_epoch or checkpoint.active_epoch <= current_epoch:
            raise Unavailable("conflict")
        self._checkpoints[key] = checkpoint


@dataclass
class _StoredEvent:
    envelope_bytes: bytes
    envelope_sha256: str
    received_at: str
    data: dict[str, Any]


@dataclass
class _StreamState:
    registration: Registration
    registrations_by_project: dict[str, Registration] = field(default_factory=dict)
    complete_projects: frozenset[str] | None = None
    max_sequence: int = 0
    seen_sequences: set[int] = field(default_factory=set)
    unresolved_gaps: dict[int, str] = field(default_factory=dict)
    session_id: str | None = None
    epoch: int | None = None


class ControlTowerProjection:
    """Project-agnostic, read-only observability projection for F006."""

    def __init__(
        self,
        *,
        watchdog_authority: CheckpointAuthorityProtocol | None = None,
    ) -> None:
        self._projects: dict[str, ProjectConfig] = {}
        self._streams: dict[str, _StreamState] = {}
        self._events_by_id: dict[str, _StoredEvent] = {}
        self._events_by_stream_seq: dict[tuple[str, int], _StoredEvent] = {}
        self._timeline_order: list[tuple[str, int]] = []
        self._quarantine: list[QuarantineRecord] = []

        # Derived state
        self._tasks: dict[tuple[str, str], dict[str, Any]] = {}
        self._task_metadata: dict[tuple[str, str], TaskMetadata] = {}
        self._deliveries: dict[tuple[str, str], DeliveryRecord] = {}
        self._workers: dict[tuple[str, str], dict[str, Any]] = {}
        self._worker_history: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self._worker_read_failures: dict[tuple[str, str], WorkerReadFailure] = {}
        self._evidence: dict[tuple[str, str], EvidenceRecord] = {}
        self._gates: dict[tuple[str, str, int, str, str, str], QualityGateRecord] = {}

        # Watchdog §6.4 session & checkpoint tracking
        self._watchdog_authority: CheckpointAuthorityProtocol = (
            watchdog_authority if watchdog_authority is not None else WatchdogEpochAuthority()
        )
        self._watchdog_registrations: dict[tuple[str, str], list[WatchdogSessionRegistration]] = {}
        self._watchdog_active_session: dict[tuple[str, str], WatchdogSessionRegistration] = {}
        self._watchdog_stream_sessions: dict[str, WatchdogSessionRegistration] = {}
        self._watchdog_unavailable: dict[tuple[str, str], str] = {}
        self._legacy_device_counts: dict[str, Any] | None = None
        self._dotmail_status: dict[str, Any] = {"enabled": False, "status": "not_configured"}

    # --- Registration & Configuration ---

    def register_project(self, config: ProjectConfig) -> None:
        if not matches(ID, config.project_id):
            raise ValueError("invalid project_id")
        if config.worker_freshness_threshold_seconds < 1:
            raise ValueError("worker_freshness_threshold_seconds must be >= 1")
        if contains_sensitive_data(config.name):
            raise ValueError("project name contains sensitive data")
        self._projects[config.project_id] = config

    def register_stream(
        self,
        registration: Registration,
        *,
        complete_projects: frozenset[str] | None = None,
    ) -> None:
        if registration.project not in self._projects:
            raise ValueError(f"unregistered project: {registration.project}")
        existing = self._streams.get(registration.stream)
        if existing is not None:
            if existing.registration.system != registration.system or existing.registration.device != registration.device:
                raise ValueError("cannot rebind stream to different system or device")
            existing.registrations_by_project[registration.project] = registration
            if complete_projects is not None:
                existing.complete_projects = complete_projects | {registration.project}
            elif existing.complete_projects is not None:
                existing.complete_projects = existing.complete_projects | {registration.project}
            return
        self._streams[registration.stream] = _StreamState(
            registration=registration,
            registrations_by_project={registration.project: registration},
            complete_projects=complete_projects,
        )

    def register_complete_stream(
        self,
        stream_id: str,
        system: str,
        device_id: str,
        registrations_by_project: dict[str, Registration],
    ) -> None:
        projects = frozenset(registrations_by_project.keys())
        for project_id, reg in registrations_by_project.items():
            if reg.stream != stream_id or reg.system != system or reg.device != device_id or reg.project != project_id:
                raise ValueError("inconsistent complete stream registration")
            self.register_stream(reg, complete_projects=projects)

    def _registration_for(self, stream_id: str, project_id: str) -> Registration | None:
        state = self._streams.get(stream_id)
        if state is None:
            return None
        if project_id in state.registrations_by_project:
            return state.registrations_by_project[project_id]
        if state.registration.project == project_id:
            return state.registration
        if state.complete_projects is not None and project_id in state.complete_projects:
            reg = state.registration
            return Registration(
                stream=reg.stream,
                system=reg.system,
                device=reg.device,
                project=project_id,
                task_ids=reg.task_ids,
                message_ids=reg.message_ids,
                worker_ids=reg.worker_ids,
                stages=reg.stages or self._projects[project_id].stages,
                evidence_allowed=reg.evidence_allowed,
            )
        return None

    # --- Watchdog §6.4 Session Registration & Rebuild ---

    def register_watchdog_session(
        self,
        reg: WatchdogSessionRegistration,
        *,
        worker_registrations: dict[str, Registration] | None = None,
    ) -> IngestResult:
        if reg.system != "Watchdog":
            return IngestResult("rejected", reason="invalid_system")
        if not all(matches(ID, v) for v in (reg.device_id, reg.publisher, reg.session_id, reg.stream_id)):
            return IngestResult("rejected", reason="invalid_fields")
        if not number(reg.epoch) or not reg.allowed_scopes:
            return IngestResult("rejected", reason="invalid_epoch_or_scopes")
        for scope in reg.allowed_scopes:
            if scope not in self._projects:
                return IngestResult("rejected", reason="unauthorized_scope")

        key = (reg.device_id, reg.system)
        history = self._watchdog_registrations.setdefault(key, [])

        # Check idempotent repeat or conflict
        for prev in history:
            if prev.epoch == reg.epoch:
                if prev.canonical_bytes() == reg.canonical_bytes():
                    return IngestResult("replayed", stream_id=reg.stream_id)
                return IngestResult("rejected", reason="epoch_conflict", stream_id=reg.stream_id)
            if prev.stream_id == reg.stream_id:
                return IngestResult("rejected", reason="stream_reuse", stream_id=reg.stream_id)

        active = self._watchdog_active_session.get(key)
        expected_epoch = 0 if active is None else active.epoch
        if reg.epoch <= expected_epoch:
            return IngestResult("rejected", reason="stale_epoch", stream_id=reg.stream_id)

        # Commit checkpoint to external authority BEFORE exposing new active epoch
        new_history = [*history, reg]
        history_digest = digest(canonical([item.canonical_bytes().decode("ascii") for item in new_history]))
        checkpoint = WatchdogCheckpoint(
            device_id=reg.device_id,
            system=reg.system,
            active_epoch=reg.epoch,
            history_digest=history_digest,
        )
        try:
            self._watchdog_authority.commit_checkpoint(reg.device_id, reg.system, expected_epoch, checkpoint)
        except Unavailable as exc:
            self._watchdog_unavailable[key] = str(exc)
            return IngestResult("rejected", reason=f"checkpoint_{exc}", stream_id=reg.stream_id)

        # Persist history & expose new active epoch
        self._watchdog_registrations[key] = new_history
        self._watchdog_active_session[key] = reg
        self._watchdog_stream_sessions[reg.stream_id] = reg
        self._watchdog_unavailable.pop(key, None)

        # Register streams for each allowed scope
        for scope in sorted(reg.allowed_scopes):
            stream_reg = (
                worker_registrations[scope]
                if worker_registrations and scope in worker_registrations
                else Registration(
                    stream=reg.stream_id,
                    system="Watchdog",
                    device=reg.device_id,
                    project=scope,
                    worker_ids=reg.worker_ids,
                )
            )
            self.register_stream(stream_reg, complete_projects=reg.allowed_scopes)
            self._streams[reg.stream_id].session_id = reg.session_id
            self._streams[reg.stream_id].epoch = reg.epoch

        # New session starts with no-scan -> current worker observations become unobserved
        for scope in reg.allowed_scopes:
            for worker_id in reg.worker_ids:
                wkey = (scope, worker_id)
                existing = self._workers.get(wkey)
                if existing is not None:
                    self._worker_history.setdefault(wkey, []).append(dict(existing))
                self._workers[wkey] = {
                    "project_id": scope,
                    "worker_id": worker_id,
                    "phase": "unobserved",
                    "raw_freshness": "unknown",
                    "heartbeat_at": None,
                    "occurred_at": None,
                    "observed_at": None,
                    "source_mode": "cloud",
                    "session_id": reg.session_id,
                    "epoch": reg.epoch,
                    "has_active_observation": False,
                }
        return IngestResult("accepted", stream_id=reg.stream_id)

    def verify_watchdog_checkpoint(self, device_id: str, system: str = "Watchdog") -> bool:
        """Verify restored Watchdog registration history against external authority (§6.4)."""
        key = (device_id, system)
        try:
            checkpoint = self._watchdog_authority.get_checkpoint(device_id, system)
        except Unavailable as exc:
            self._watchdog_unavailable[key] = str(exc)
            return False

        history = self._watchdog_registrations.get(key, [])
        if checkpoint is None:
            if history:
                self._watchdog_unavailable[key] = "missing_checkpoint"
                return False
            self._watchdog_unavailable.pop(key, None)
            return True

        if not history:
            self._watchdog_unavailable[key] = "missing_history"
            return False

        latest = history[-1]
        expected_digest = digest(canonical([item.canonical_bytes().decode("ascii") for item in history]))
        if latest.epoch != checkpoint.active_epoch or expected_digest != checkpoint.history_digest:
            self._watchdog_unavailable[key] = "checkpoint_mismatch"
            return False

        self._watchdog_unavailable.pop(key, None)
        return True

    def rebuild_watchdog_state(
        self,
        *,
        device_id: str,
        registrations: list[WatchdogSessionRegistration],
        envelopes: list[bytes],
        authority: CheckpointAuthorityProtocol,
        received_at: str,
    ) -> dict[str, Any]:
        """Rebuild Watchdog projection from retained registrations & events, verified against authority."""
        self._watchdog_authority = authority
        key = (device_id, "Watchdog")
        self._watchdog_registrations[key] = list(registrations)
        if registrations:
            latest = registrations[-1]
            self._watchdog_active_session[key] = latest
            for reg in registrations:
                self._watchdog_stream_sessions[reg.stream_id] = reg
                for scope in sorted(reg.allowed_scopes):
                    self.register_stream(
                        Registration(
                            stream=reg.stream_id,
                            system="Watchdog",
                            device=reg.device_id,
                            project=scope,
                            worker_ids=reg.worker_ids,
                        ),
                        complete_projects=reg.allowed_scopes,
                    )
                    self._streams[reg.stream_id].session_id = reg.session_id
                    self._streams[reg.stream_id].epoch = reg.epoch
                for scope in reg.allowed_scopes:
                    for worker_id in reg.worker_ids:
                        self._workers[(scope, worker_id)] = {
                            "project_id": scope,
                            "worker_id": worker_id,
                            "phase": "unobserved",
                            "raw_freshness": "unknown",
                            "heartbeat_at": None,
                            "occurred_at": None,
                            "observed_at": None,
                            "source_mode": "cloud",
                            "session_id": reg.session_id,
                            "epoch": reg.epoch,
                            "has_active_observation": False,
                        }

        ok = self.verify_watchdog_checkpoint(device_id, "Watchdog")
        for raw in envelopes:
            self.ingest_envelope(raw, received_at=received_at)

        if not ok:
            reason = self._watchdog_unavailable.get(key, "unavailable")
            return {"status": "unavailable", "reason": reason}
        return {"status": "available", "active_epoch": registrations[-1].epoch if registrations else 0}

    # --- Event Ingestion & Quarantine ---

    def _quarantine_record(
        self,
        reason: str,
        received_at: str,
        *,
        stream_id: str | None = None,
        sequence: int | None = None,
        event_id: str | None = None,
        project_id: str | None = None,
    ) -> IngestResult:
        safe_stream = stream_id if stream_id and matches(ID, stream_id) else None
        safe_event = event_id if event_id and matches(ID, event_id) else None
        safe_project = project_id if project_id and matches(ID, project_id) else None
        safe_seq = sequence if number(sequence) else None
        self._quarantine.append(
            QuarantineRecord(
                reason=reason,
                recorded_at=received_at,
                stream_id=safe_stream,
                sequence=safe_seq,
                event_id=safe_event,
                project_id=safe_project,
            )
        )
        return IngestResult("quarantined", reason=reason, event_id=safe_event, stream_id=safe_stream, sequence=safe_seq)

    def ingest_envelope(self, raw: bytes, *, received_at: str) -> IngestResult:
        if not timestamp(received_at):
            raise ValueError("invalid received_at")
        try:
            prelim = decode(raw)
        except InvalidEvent as exc:
            return self._quarantine_record(str(exc), received_at)

        if not isinstance(prelim, dict):
            return self._quarantine_record("schema", received_at)

        if prelim.get("schema_version") != "1":
            return self._quarantine_record(
                "unsupported_version",
                received_at,
                stream_id=prelim.get("source_stream_id"),
                sequence=prelim.get("source_sequence"),
                event_id=prelim.get("event_id"),
                project_id=prelim.get("project_id"),
            )

        stream_id = prelim.get("source_stream_id")
        project_id = prelim.get("project_id")
        event_id = prelim.get("event_id")
        sequence = prelim.get("source_sequence")

        # Authorization / scope registration check BEFORE deduplication (V1-09)
        if not isinstance(stream_id, str) or not isinstance(project_id, str):
            return self._quarantine_record("scope", received_at, event_id=event_id)
        if project_id not in self._projects:
            return self._quarantine_record("unauthorized_scope", received_at, stream_id=stream_id, sequence=sequence, event_id=event_id)

        registration = self._registration_for(stream_id, project_id)
        if registration is None:
            return self._quarantine_record(
                "unknown_stream",
                received_at,
                stream_id=stream_id,
                sequence=sequence,
                event_id=event_id,
                project_id=project_id,
            )

        try:
            canon = validate(raw, registration)
        except InvalidEvent as exc:
            return self._quarantine_record(
                str(exc),
                received_at,
                stream_id=stream_id,
                sequence=sequence,
                event_id=event_id,
                project_id=project_id,
            )

        parsed = decode(canon)
        if contains_sensitive_data(parsed):
            return self._quarantine_record(
                "redaction_rejected",
                received_at,
                stream_id=stream_id,
                sequence=sequence,
                event_id=event_id,
                project_id=project_id,
            )

        # Idempotency & conflict checks
        existing_by_id = self._events_by_id.get(event_id)
        if existing_by_id is not None:
            if existing_by_id.envelope_bytes == canon:
                return IngestResult("replayed", event_id=event_id, stream_id=stream_id, sequence=sequence)
            return self._quarantine_record(
                "event_id_conflict",
                received_at,
                stream_id=stream_id,
                sequence=sequence,
                event_id=event_id,
                project_id=project_id,
            )

        existing_by_pos = self._events_by_stream_seq.get((stream_id, sequence))
        if existing_by_pos is not None:
            return self._quarantine_record(
                "sequence_collision",
                received_at,
                stream_id=stream_id,
                sequence=sequence,
                event_id=event_id,
                project_id=project_id,
            )

        stored = _StoredEvent(
            envelope_bytes=canon,
            envelope_sha256=digest(canon),
            received_at=received_at,
            data=parsed,
        )
        self._events_by_id[event_id] = stored
        self._events_by_stream_seq[(stream_id, sequence)] = stored
        self._timeline_order.append((stream_id, sequence))

        stream_state = self._streams[stream_id]
        if sequence > stream_state.max_sequence:
            stream_state.max_sequence = sequence
        stream_state.seen_sequences.add(sequence)
        stream_state.unresolved_gaps.pop(sequence, None)

        self._apply_event(parsed, stream_state)
        return IngestResult("accepted", event_id=event_id, stream_id=stream_id, sequence=sequence)

    def _apply_event(self, event: dict[str, Any], stream_state: _StreamState) -> None:
        kind = event["event_type"]
        project_id = event["project_id"]
        seq = event["source_sequence"]
        occurred_at = event["occurred_at"]
        observed_at = event["observed_at"]
        payload = event["payload"]

        if kind in ("task.lifecycle_observed", "task.stage_changed"):
            task_id = event["task_id"]
            tkey = (project_id, task_id)
            current = self._tasks.setdefault(
                tkey,
                {
                    "project_id": project_id,
                    "task_id": task_id,
                    "lifecycle_state": None,
                    "attempt": None,
                    "candidate_commit": None,
                    "stage": None,
                    "previous_stage": None,
                    "occurred_at": None,
                    "observed_at": None,
                    "last_seq_lifecycle": 0,
                    "last_seq_stage": 0,
                },
            )
            if kind == "task.lifecycle_observed":
                # Never rewind newer projection on out-of-order/late arrival
                if seq >= current["last_seq_lifecycle"]:
                    current["last_seq_lifecycle"] = seq
                    current["lifecycle_state"] = payload["state"]
                    current["attempt"] = event["attempt"]
                    if event["candidate_commit"] is not None:
                        current["candidate_commit"] = event["candidate_commit"]
                    current["occurred_at"] = occurred_at
                    current["observed_at"] = observed_at
            else:
                if seq >= current["last_seq_stage"]:
                    current["last_seq_stage"] = seq
                    current["previous_stage"] = payload["previous_stage"]
                    current["stage"] = payload["stage"]
                    if current["attempt"] is None or event["attempt"] > current["attempt"]:
                        current["attempt"] = event["attempt"]
                    if event["candidate_commit"] is not None:
                        current["candidate_commit"] = event["candidate_commit"]
                    current["occurred_at"] = occurred_at
                    current["observed_at"] = observed_at
            return

        if kind == "delivery.state_observed":
            msg_id = payload["message_id"]
            dkey = (project_id, msg_id)
            existing = self._deliveries.get(dkey)
            if existing is None or (existing.occurred_at or "") <= occurred_at:
                self._deliveries[dkey] = DeliveryRecord(
                    project_id=project_id,
                    message_id=msg_id,
                    state=payload["state"],
                    task_id=event["task_id"],
                    attempt=event["attempt"],
                    destination_class=existing.destination_class if existing else "unknown",
                    receipt_source="F002",
                    reconciliation_status="reconciled" if payload["state"] != "unknown" else "pending",
                    occurred_at=occurred_at,
                    observed_at=observed_at,
                )
            return

        if kind == "worker.observed":
            worker_id = payload["worker_id"]
            wkey = (project_id, worker_id)
            session_reg = self._watchdog_stream_sessions.get(event["source_stream_id"])
            active_reg = self._watchdog_active_session.get((event["source"]["device_id"], "Watchdog"))
            is_active = session_reg is None or active_reg is None or session_reg.session_id == active_reg.session_id
            record = {
                "project_id": project_id,
                "worker_id": worker_id,
                "phase": payload["phase"],
                "raw_freshness": payload["raw_freshness"],
                "heartbeat_at": payload["heartbeat_at"],
                "occurred_at": occurred_at,
                "observed_at": observed_at,
                "source_mode": "cloud",
                "session_id": stream_state.session_id,
                "epoch": stream_state.epoch,
                "last_seq": seq,
                "has_active_observation": True,
            }
            if not is_active:
                self._worker_history.setdefault(wkey, []).append(record)
                return
            current = self._workers.get(wkey)
            if current is None or seq >= current.get("last_seq", 0):
                self._workers[wkey] = record

    # --- Backfill & Stream Gap Detection (§6.3, §11) ---

    def stream_gaps(self, principal: Principal, stream_id: str) -> list[dict[str, Any]]:
        """Return missing sequence positions ONLY for an authorized complete-stream operator."""
        state = self._streams.get(stream_id)
        if state is None:
            raise UnauthorizedError("unknown stream")
        required_scopes = state.complete_projects or frozenset({state.registration.project})
        if stream_id not in principal.complete_streams or not required_scopes <= principal.allowed_projects:
            raise UnauthorizedError("complete stream authorization required")
        gaps: list[dict[str, Any]] = []
        for seq in range(1, state.max_sequence + 1):
            if seq not in state.seen_sequences:
                gaps.append({
                    "sequence": seq,
                    "status": state.unresolved_gaps.get(seq, "missing"),
                })
        return gaps

    def backfill_from_journal(
        self,
        journal_path: Path,
        authority: RepairAuthority,
        principal: Principal,
        stream_id: str,
        first: int,
        last: int,
        *,
        received_at: str,
    ) -> dict[str, Any]:
        """Authorized complete-stream backfill via f006_export.journal.read_originals."""
        state = self._streams.get(stream_id)
        if state is None:
            raise UnauthorizedError("unknown stream")
        required_scopes = state.complete_projects or frozenset({state.registration.project})
        if stream_id not in principal.complete_streams or not required_scopes <= principal.allowed_projects:
            raise UnauthorizedError("complete stream repair access denied")

        try:
            originals = read_originals(journal_path, authority, principal.principal_id, stream_id, first, last)
        except Unavailable as exc:
            reason = str(exc)
            if reason == "denied":
                raise UnauthorizedError("repair authority denied") from None
            for seq in range(first, last + 1):
                if seq not in state.seen_sequences:
                    state.unresolved_gaps[seq] = reason
            return {"status": "unresolved", "reason": reason, "replayed": 0}

        accepted = 0
        for orig in originals:
            res = self.ingest_envelope(orig.envelope, received_at=received_at)
            if res.status == "accepted":
                accepted += 1
        return {"status": "repaired", "replayed": accepted}

    # --- Metadata, Evidence, Quality Gates, Outage Inputs ---

    def set_task_metadata(self, metadata: TaskMetadata) -> None:
        if metadata.project_id not in self._projects:
            raise ValueError("unregistered project")
        if metadata.evaluation_verdict is not None and metadata.evaluation_verdict not in _VERDICTS:
            raise ValueError("invalid evaluation verdict")
        if contains_sensitive_data(metadata.objective) or contains_sensitive_data(metadata.blockers):
            raise ValueError("task metadata contains sensitive data")
        self._task_metadata[(metadata.project_id, metadata.task_id)] = metadata

    def record_delivery(self, record: DeliveryRecord) -> None:
        if record.project_id not in self._projects:
            raise ValueError("unregistered project")
        if record.state not in DELIVERY:
            raise ValueError("invalid delivery state")
        if contains_sensitive_data(record.destination_class):
            raise ValueError("delivery record contains sensitive data")
        self._deliveries[(record.project_id, record.message_id)] = record

    def register_evidence(self, evidence: EvidenceRecord) -> None:
        if evidence.project_id not in self._projects:
            raise ValueError("unregistered project")
        if contains_sensitive_data(evidence.summary):
            raise ValueError("evidence summary contains sensitive data")
        self._evidence[(evidence.project_id, evidence.ref_id)] = evidence

    def record_quality_gate(self, gate: QualityGateRecord) -> None:
        if gate.project_id not in self._projects:
            raise ValueError("unregistered project")
        if gate.role not in _GATE_ROLES or gate.status not in _GATE_STATUSES:
            raise ValueError("invalid gate role or status")
        if gate.attempt < 1 or not matches(re.compile(r"[0-9a-f]{40}"), gate.candidate_commit):
            raise ValueError("gate requires positive attempt and 40-hex candidate_commit")
        if contains_sensitive_data(gate.skip_reasons):
            raise ValueError("gate skip reasons contain sensitive data")
        key = (gate.project_id, gate.task_id, gate.attempt, gate.candidate_commit, gate.role, gate.gate_kind)
        self._gates[key] = gate

    def record_worker_read_failure(self, failure: WorkerReadFailure) -> None:
        if failure.project_id not in self._projects:
            raise ValueError("unregistered project")
        self._worker_read_failures[(failure.project_id, failure.worker_id)] = failure

    def clear_worker_read_failure(self, project_id: str, worker_id: str) -> None:
        self._worker_read_failures.pop((project_id, worker_id), None)

    def set_legacy_device_counts(self, counts: dict[str, Any] | None) -> None:
        self._legacy_device_counts = dict(counts) if counts is not None else None

    def set_dotmail_status(self, *, enabled: bool, status: str) -> None:
        self._dotmail_status = {"enabled": enabled, "status": status}

    # --- Authorized Read Queries ---

    def _require_project_access(self, principal: Principal, project_id: str) -> ProjectConfig:
        if project_id not in self._projects or project_id not in principal.allowed_projects:
            raise UnauthorizedError(f"unauthorized project: {project_id}")
        return self._projects[project_id]

    def evidence_lookup(self, principal: Principal, project_id: str, ref_id: str) -> dict[str, Any] | None:
        self._require_project_access(principal, project_id)
        rec = self._evidence.get((project_id, ref_id))
        if rec is None:
            return None
        return {
            "project_id": rec.project_id,
            "ref_id": rec.ref_id,
            "digest": rec.digest,
            "subject_task_id": rec.subject_task_id,
            "subject_attempt": rec.subject_attempt,
            "candidate_commit": rec.candidate_commit,
            "kind": rec.kind,
            "verified": rec.verified,
            "summary": redact_text(rec.summary),
        }

    def _gate_rollup_for_task(self, project_id: str, task_id: str, attempt: int | None, candidate: str | None) -> dict[str, Any]:
        matching = [
            g for g in self._gates.values()
            if g.project_id == project_id and g.task_id == task_id
            and (attempt is None or g.attempt == attempt)
            and (candidate is None or g.candidate_commit == candidate)
        ]
        builder_gates = [g for g in matching if g.role in ("builder", "ci")]
        evaluator_gates = [g for g in matching if g.role == "evaluator"]

        f005_gates = [g for g in matching if g.gate_kind == "f005_architecture_review"]
        f005_present = any(g.status == "passed" and g.provenance_verified for g in f005_gates)
        evaluator_accepted = (
            bool(evaluator_gates)
            and all(g.status == "passed" and g.provenance_verified for g in evaluator_gates)
            and any(g.gate_kind == "f005_architecture_review" and g.status == "passed" and g.provenance_verified for g in evaluator_gates)
        )
        has_failed = any(g.status == "failed" for g in matching)
        has_unverified = any(not g.provenance_verified for g in matching)

        if has_failed:
            rollup = "failed"
        elif not f005_present or any(g.status in ("blocked", "missing") for g in matching):
            rollup = "blocked"
        elif evaluator_accepted and not has_unverified:
            rollup = "accepted"
        else:
            rollup = "pending_evaluation"

        return {
            "rollup_status": rollup,
            "f005_present": f005_present,
            "evaluator_accepted": evaluator_accepted,
            "has_unverified": has_unverified,
            "builder_gates": [self._gate_dict(g) for g in builder_gates],
            "evaluator_gates": [self._gate_dict(g) for g in evaluator_gates],
        }

    @staticmethod
    def _gate_dict(g: QualityGateRecord) -> dict[str, Any]:
        return {
            "project_id": g.project_id,
            "task_id": g.task_id,
            "attempt": g.attempt,
            "candidate_commit": g.candidate_commit,
            "role": g.role,
            "gate_kind": g.gate_kind,
            "status": g.status,
            "provenance": "verified" if g.provenance_verified else "unverified",
            "provenance_verified": g.provenance_verified,
            "reviewer_id": g.reviewer_id,
            "report_ref": g.report_ref,
            "report_digest": g.report_digest,
            "timestamp": g.timestamp,
            "passed_count": g.passed_count,
            "failed_count": g.failed_count,
            "skipped_count": g.skipped_count,
            "skip_reasons": list(g.skip_reasons),
            "coverage_pct": g.coverage_pct,
        }

    def _worker_view(self, project_id: str, worker_id: str, now_utc: str) -> dict[str, Any]:
        cfg = self._projects[project_id]
        raw = self._workers.get((project_id, worker_id))
        failure = self._worker_read_failures.get((project_id, worker_id))
        device_unavailable = None
        for (dev_id, sys_name), reason in self._watchdog_unavailable.items():
            if sys_name == "Watchdog":
                device_unavailable = reason
                break

        read_error = failure.error_category if failure else device_unavailable
        if raw is None:
            return {
                "project_id": project_id,
                "worker_id": worker_id,
                "phase": "unobserved",
                "raw_freshness": "unknown",
                "heartbeat_at": None,
                "occurred_at": None,
                "observed_at": None,
                "source_mode": "cloud",
                **compute_freshness(
                    now_utc=now_utc,
                    threshold_seconds=cfg.worker_freshness_threshold_seconds,
                    read_error=read_error,
                    has_active_observation=False,
                ),
            }

        fresh_info = compute_freshness(
            now_utc=now_utc,
            occurred_at=raw["occurred_at"],
            heartbeat_at=raw["heartbeat_at"],
            raw_freshness=raw["raw_freshness"],
            threshold_seconds=cfg.worker_freshness_threshold_seconds,
            read_error=read_error,
            has_active_observation=raw.get("has_active_observation", True),
        )
        return {
            "project_id": project_id,
            "worker_id": worker_id,
            "phase": raw["phase"],
            "raw_freshness": raw["raw_freshness"],
            "heartbeat_at": raw["heartbeat_at"],
            "occurred_at": raw["occurred_at"],
            "observed_at": raw["observed_at"],
            "source_mode": raw["source_mode"],
            "session_id": raw.get("session_id"),
            "epoch": raw.get("epoch"),
            **fresh_info,
        }

    def _task_view(self, project_id: str, task_id: str) -> dict[str, Any]:
        t = self._tasks.get((project_id, task_id), {})
        meta = self._task_metadata.get((project_id, task_id))
        attempt = t.get("attempt")
        candidate = t.get("candidate_commit")
        milestones = meta.milestones if meta else ()
        completed_ms = sum(1 for m in milestones if m.completed)
        total_ms = len(milestones)
        progress_pct: float | None = None
        if meta and meta.milestones_predeclared and total_ms > 0:
            total_w = sum(m.weight for m in milestones)
            if total_w > 0 and all(m.weight > 0 for m in milestones):
                progress_pct = round(100.0 * sum(m.weight for m in milestones if m.completed) / total_w, 1)

        gate_rollup = self._gate_rollup_for_task(project_id, task_id, attempt, candidate)
        deliveries = [
            {
                "message_id": d.message_id,
                "state": d.state,
                "attempt": d.attempt,
                "destination_class": d.destination_class,
                "receipt_source": d.receipt_source,
                "reconciliation_status": d.reconciliation_status,
                "occurred_at": d.occurred_at,
            }
            for d in self._deliveries.values()
            if d.project_id == project_id and d.task_id == task_id
        ]
        return {
            "project_id": project_id,
            "task_id": task_id,
            "lifecycle_state": t.get("lifecycle_state"),
            "evaluation_verdict": meta.evaluation_verdict if meta else None,
            "stage": t.get("stage"),
            "previous_stage": t.get("previous_stage"),
            "stage_blocked": meta.stage_blocked if meta else False,
            "attempt": attempt,
            "candidate_commit": candidate,
            "objective": redact_text(meta.objective) if meta else "",
            "acceptance_criteria": [redact_text(c) for c in meta.acceptance_criteria] if meta else [],
            "dependencies": list(meta.dependencies) if meta else [],
            "approvals_pending": list(meta.approvals_pending) if meta else [],
            "blockers": [redact_text(b) for b in meta.blockers] if meta else [],
            "builder_id": meta.builder_id if meta else None,
            "workspace_label": redact_text(meta.workspace_label) if meta and meta.workspace_label else None,
            "milestones_completed": completed_ms,
            "milestones_total": total_ms,
            "progress_pct": progress_pct,
            "occurred_at": t.get("occurred_at"),
            "observed_at": t.get("observed_at"),
            "quality_gates": gate_rollup,
            "deliveries": deliveries,
        }

    def timeline(
        self,
        principal: Principal,
        *,
        project_id: str | None = None,
        task_id: str | None = None,
        attempt: int | None = None,
        worker_id: str | None = None,
        event_type: str | None = None,
        candidate_commit: str | None = None,
        cursor: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        if project_id is not None:
            self._require_project_access(principal, project_id)
            target_projects = {project_id}
        else:
            target_projects = set(principal.allowed_projects) & set(self._projects.keys())

        items: list[dict[str, Any]] = []
        for idx, (stream_id, seq) in enumerate(self._timeline_order):
            if idx < cursor:
                continue
            stored = self._events_by_stream_seq[(stream_id, seq)]
            ev = stored.data
            if ev["project_id"] not in target_projects:
                continue
            if task_id is not None and ev["task_id"] != task_id:
                continue
            if attempt is not None and ev["attempt"] != attempt:
                continue
            if event_type is not None and ev["event_type"] != event_type:
                continue
            if candidate_commit is not None and ev["candidate_commit"] != candidate_commit:
                continue
            if worker_id is not None and ev["payload"].get("worker_id") != worker_id:
                continue

            # Project-only views withhold global sequence numbers & stream watermarks (§6.3)
            full_stream_authorized = (
                stream_id in principal.complete_streams
                and (self._streams[stream_id].complete_projects or {ev["project_id"]}) <= principal.allowed_projects
            )
            entry: dict[str, Any] = {
                "event_id": ev["event_id"],
                "event_type": ev["event_type"],
                "project_id": ev["project_id"],
                "task_id": ev["task_id"],
                "attempt": ev["attempt"],
                "candidate_commit": ev["candidate_commit"],
                "occurred_at": ev["occurred_at"],
                "observed_at": ev["observed_at"],
                "received_at": stored.received_at,
                "source_system": ev["source"]["system"],
                "payload": ev["payload"],
                "evidence_refs": [
                    ref for ref in ev["evidence_refs"]
                    if (ev["project_id"], ref) in self._evidence
                ],
            }
            if full_stream_authorized:
                entry["source_stream_id"] = stream_id
                entry["source_sequence"] = seq
            items.append(entry)
            if len(items) >= limit:
                return {"events": items, "next_cursor": idx + 1, "end": False}
        return {"events": items, "next_cursor": len(self._timeline_order), "end": True}

    def snapshot(
        self,
        principal: Principal,
        *,
        now_utc: str,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        _parse_utc(now_utc)
        if project_id is not None:
            self._require_project_access(principal, project_id)
            visible_projects = [project_id]
        else:
            visible_projects = sorted(p for p in self._projects if p in principal.allowed_projects)

        projects_out: list[dict[str, Any]] = []
        tasks_out: list[dict[str, Any]] = []
        workers_out: list[dict[str, Any]] = []
        deliveries_out: list[dict[str, Any]] = []
        gates_out: list[dict[str, Any]] = []

        lifecycle_counts: dict[str, int] = {}
        delivery_counts: dict[str, int] = {}
        live_worker_count = 0
        non_live_worker_count = 0

        for pid in visible_projects:
            cfg = self._projects[pid]
            p_tasks = sorted({tid for (p, tid) in self._tasks if p == pid} | {tid for (p, tid) in self._task_metadata if p == pid})
            p_task_views = [self._task_view(pid, tid) for tid in p_tasks]
            tasks_out.extend(p_task_views)
            for tv in p_task_views:
                ls = tv["lifecycle_state"] or "unobserved"
                lifecycle_counts[ls] = lifecycle_counts.get(ls, 0) + 1

            p_workers = sorted({wid for (p, wid) in self._workers if p == pid} | {wid for (p, wid) in self._worker_read_failures if p == pid})
            for wid in p_workers:
                wv = self._worker_view(pid, wid, now_utc)
                workers_out.append(wv)
                if wv["freshness"] == "fresh":
                    live_worker_count += 1
                else:
                    non_live_worker_count += 1

            for (p, _mid), d in sorted(self._deliveries.items()):
                if p != pid:
                    continue
                deliveries_out.append({
                    "project_id": d.project_id,
                    "message_id": d.message_id,
                    "state": d.state,
                    "task_id": d.task_id,
                    "attempt": d.attempt,
                    "destination_class": d.destination_class,
                    "receipt_source": d.receipt_source,
                    "reconciliation_status": d.reconciliation_status,
                    "occurred_at": d.occurred_at,
                })
                delivery_counts[d.state] = delivery_counts.get(d.state, 0) + 1

            for g in self._gates.values():
                if g.project_id == pid:
                    gates_out.append(self._gate_dict(g))

            latest_update = max(
                [tv["occurred_at"] for tv in p_task_views if tv["occurred_at"]]
                + [wv["occurred_at"] for wv in workers_out if wv["project_id"] == pid and wv["occurred_at"]],
                default=None,
            )
            projects_out.append({
                "project_id": pid,
                "name": cfg.name,
                "repo_allowlist": list(cfg.repo_allowlist),
                "branch_allowlist": list(cfg.branch_allowlist),
                "stages": sorted(cfg.stages),
                "latest_update": latest_update,
                "worker_freshness_threshold_seconds": cfg.worker_freshness_threshold_seconds,
                "progress_stagnation_threshold_seconds": cfg.progress_stagnation_threshold_seconds,
            })

        # Stream gaps ONLY for streams where principal has full complete_stream authority
        authorized_gaps: dict[str, list[dict[str, Any]]] = {}
        for stream_id, state in self._streams.items():
            required = state.complete_projects or frozenset({state.registration.project})
            if stream_id in principal.complete_streams and required <= principal.allowed_projects:
                gaps = self.stream_gaps(principal, stream_id)
                if gaps:
                    authorized_gaps[stream_id] = gaps

        timeline_page = self.timeline(principal, project_id=project_id, limit=200)

        out: dict[str, Any] = {
            "as_of": now_utc,
            "projects": projects_out,
            "overview": {
                "as_of": now_utc,
                "lifecycle_counts": lifecycle_counts,
                "delivery_counts": delivery_counts,
                "live_worker_count": live_worker_count,
                "non_live_worker_count": non_live_worker_count,
                "quarantine_count": len(self._quarantine) if principal.device_wide else None,
            },
            "tasks": tasks_out,
            "workers": workers_out,
            "deliveries": deliveries_out,
            "quality_gates": gates_out,
            "timeline": timeline_page["events"],
            "dotmail": dict(self._dotmail_status),
        }
        if authorized_gaps:
            out["stream_gaps"] = authorized_gaps
        # Project views withhold legacy device-wide counts (§4.4)
        if principal.device_wide and project_id is None and self._legacy_device_counts is not None:
            out["legacy_device_counts"] = dict(self._legacy_device_counts)
        return out
