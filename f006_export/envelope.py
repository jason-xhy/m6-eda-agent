"""Closed F006 v1 wire schema and registration checks."""

from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import re
from typing import Callable


MAX_SEQUENCE = 9007199254740991
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
COMMIT = re.compile(r"[0-9a-f]{40}")
SYSTEMS = {"F003": "supervisor", "F002": "delivery", "Watchdog": "watchdog"}
PRECLAIM = frozenset({"waiting_approval", "queued", "ready", "blocked", "cancelled"})
LIFECYCLE = PRECLAIM | {"running", "awaiting_evaluation", "interrupted", "completed", "failed"}
DELIVERY = frozenset({"pending", "sending", "delivered", "retry_wait", "failed", "unknown"})
PHASES = frozenset({"polling", "idle", "degraded", "stopped", "intake_complete", "unobserved"})
FRESHNESS = frozenset({"recent", "stale", "unknown", "clock_anomaly"})
KEYS = frozenset({
    "schema_version", "event_id", "event_type", "source", "source_stream_id",
    "source_sequence", "occurred_at", "observed_at", "project_id", "task_id",
    "attempt", "candidate_commit", "payload", "payload_sha256", "visibility",
    "evidence_refs",
})


class InvalidEvent(ValueError):
    """A bounded rejection that carries no input bytes."""


@dataclass(frozen=True)
class Registration:
    stream: str
    system: str
    device: str
    project: str
    task_ids: frozenset[str] = frozenset()
    message_ids: frozenset[str] = frozenset()
    worker_ids: frozenset[str] = frozenset()
    stages: frozenset[str] = frozenset()
    evidence_allowed: Callable[[str, str], bool] | None = None

    @property
    def source(self):
        return {"system": self.system, "component": SYSTEMS[self.system], "device_id": self.device}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def shape(value, keys):
    return isinstance(value, dict) and value.keys() == keys


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def timestamp(value):
    if not matches(STAMP, value):
        return False
    try:
        datetime.fromisoformat(value[:-1])
    except ValueError:
        return False
    return True


def number(value, minimum=1):
    return type(value) is int and minimum <= value <= MAX_SEQUENCE


def member(value, allowed):
    return isinstance(value, str) and value in allowed


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidEvent("duplicate_key")
        result[key] = value
    return result


def _invalid_number(_):
    raise InvalidEvent("invalid_number")


def decode(raw, limit=16384):
    if len(raw) > limit:
        raise InvalidEvent("size")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                          parse_float=_invalid_number, parse_constant=_invalid_number)
    except InvalidEvent:
        raise
    except (ValueError, RecursionError):
        raise InvalidEvent("invalid_json") from None


def _valid_payload(event, registration):
    payload = event["payload"]
    kind = event["event_type"]
    task = event["task_id"]
    attempt = event["attempt"]
    commit = event["candidate_commit"]
    if registration.system == "F003" and task is not None:
        if kind == "task.stage_changed":
            return (number(attempt) and shape(payload, {"stage", "previous_stage"})
                    and all(matches(ID, code) and code in registration.stages for code in payload.values()))
        if kind == "task.lifecycle_observed":
            return (shape(payload, {"state"}) and member(payload["state"], LIFECYCLE)
                    and (number(attempt) or (number(attempt, 0) and commit is None
                                             and payload["state"] in PRECLAIM)))
    if registration.system == "F002" and kind == "delivery.state_observed":
        return (commit is None and ((task is None and attempt is None) or
                                    (task is not None and number(attempt)))
                and shape(payload, {"message_id", "state"}) and matches(ID, payload["message_id"])
                and payload["message_id"] in registration.message_ids and member(payload["state"], DELIVERY))
    if registration.system == "Watchdog" and kind == "worker.observed":
        return (task is attempt is commit is None and not event["evidence_refs"]
                and shape(payload, {"worker_id", "phase", "raw_freshness", "heartbeat_at"})
                and matches(ID, payload["worker_id"]) and payload["worker_id"] in registration.worker_ids
                and member(payload["phase"], PHASES) and member(payload["raw_freshness"], FRESHNESS)
                and (payload["heartbeat_at"] is None or timestamp(payload["heartbeat_at"])))
    return False


def validate(raw: bytes, registration: Registration) -> bytes:
    """Validate before any identity lookup and return the canonical envelope."""
    event = decode(raw)
    if not shape(event, KEYS) or event["schema_version"] != "1" or event["visibility"] != "owner_private":
        raise InvalidEvent("schema")
    if (registration.system not in SYSTEMS or event["source"] != registration.source
            or event["source_stream_id"] != registration.stream or event["project_id"] != registration.project):
        raise InvalidEvent("scope")
    keys = ("event_id", "source_stream_id", "project_id")
    task, commit = event["task_id"], event["candidate_commit"]
    if (not all(matches(ID, event[key]) for key in keys)
            or not matches(ID, registration.device) or not number(event["source_sequence"])
            or not all(timestamp(event[key]) for key in ("occurred_at", "observed_at"))
            or (task is not None and (not matches(ID, task) or task not in registration.task_ids))
            or (commit is not None and not matches(COMMIT, commit))):
        raise InvalidEvent("fields")
    refs = event["evidence_refs"]
    if (not isinstance(refs, list) or len(refs) > 8 or not all(matches(ID, ref) for ref in refs)
            or refs != sorted(set(refs))
            or any(registration.evidence_allowed is None or
                   not registration.evidence_allowed(registration.project, ref) for ref in refs)):
        raise InvalidEvent("evidence")
    if not _valid_payload(event, registration):
        raise InvalidEvent("payload")
    payload = canonical(event["payload"])
    envelope = canonical(event)
    if len(payload) > 1024 or len(envelope) > 4096:
        raise InvalidEvent("size")
    if event["payload_sha256"] != digest(payload):
        raise InvalidEvent("payload_digest")
    return envelope
