"""Local update history for one controller-owned test installation."""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from uuid import UUID

from mac_companion.protocol import TaskError
from mac_companion.update_manifest import release_version
from mac_companion.updater import (
    RollbackFailed,
    _activate_locked,
    _active_release,
    _locked_installation,
)

_JOURNAL = "update-audit.jsonl"
_TORN = b"\x00"


@dataclass(frozen=True)
class ServiceObservation:
    version: str | None
    healthy: bool


def _check_id(operation_id: str) -> None:
    try:
        canonical = str(UUID(operation_id))
    except (AttributeError, TypeError, ValueError) as exc:
        raise TaskError("update operation requires a UUID") from exc
    if canonical != operation_id:
        raise TaskError("update operation requires a canonical UUID")


def read_audit(install_root: Path) -> dict:
    """Read complete records and report unresolved starts and torn records."""
    try:
        raw = (install_root / _JOURNAL).read_bytes()
    except FileNotFoundError:
        raw = b""
    *lines, tail = raw.split(b"\n")
    starts = {}
    terminal = {}
    records = []
    damaged_lines = []
    for number, line in enumerate(lines, 1):
        if line.endswith(_TORN):
            damaged_lines.append(number)
            continue
        record = json.loads(line)
        operation_id = record["operation_id"]
        event = record["event"]
        if event == "started" and operation_id not in starts:
            starts[operation_id] = record
        elif event in ("finished", "recovered") and operation_id in starts and operation_id not in terminal:
            terminal[operation_id] = record
        else:
            raise TaskError("invalid update audit sequence")
        records.append(record)
    return {
        "records": records, "terminal": terminal,
        "pending": {key: start for key, start in starts.items() if key not in terminal},
        "truncated_tail": bool(tail), "damaged_lines": damaged_lines,
    }


def _append(root: Path, record: dict, *, seal_tail: bool = False) -> dict:
    record = {**record, "schema_version": 1, "writer_pid": os.getpid(),
              "timestamp": datetime.now(timezone.utc).isoformat()}
    line = json.dumps(record, sort_keys=True, separators=(",", ":")).encode() + b"\n"
    # A JSON-shaped tail without its newline still lacks a record boundary.
    payload = _TORN + b"\n" + line if seal_tail else line
    with (root / _JOURNAL).open("ab", buffering=0) as stream:
        fd = stream.fileno()
        prefix_end = os.fstat(fd).st_size
        try:
            if stream.write(payload) != len(payload):
                raise OSError("short update audit append")
            os.fsync(fd)
            directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        except OSError as append_error:
            if record["event"] != "started":
                # The caller holds the installation lock. A failed terminal
                # append must leave the previous start recoverable.
                try:
                    os.ftruncate(fd, prefix_end)
                    os.fsync(fd)
                except OSError as rollback_error:
                    append_error.add_note(f"update audit rollback failed: {rollback_error}")
            raise
    return record


def _candidate_release(raw_manifest: bytes) -> str | None:
    try:
        value = json.loads(raw_manifest)["release_id"]
        release_version(value)
    except (UnicodeError, ValueError, TypeError, KeyError, TaskError):
        return None
    return value


def run_update(
    operation_id: str, raw_manifest: bytes, signature: bytes, artifact: bytes,
    public_key: bytes, install_root: Path, *, platform: str,
    restart: Callable[[], None], healthy: Callable[[str], bool],
) -> dict:
    """Run a signed update once per caller-supplied UUID under the installation lock."""
    _check_id(operation_id)
    manifest_digest = hashlib.sha256(raw_manifest).hexdigest()
    with _locked_installation(install_root):
        audit = read_audit(install_root)
        existing = audit["terminal"].get(operation_id)
        if existing:
            if existing["manifest_sha256"] != manifest_digest:
                raise TaskError("operation UUID belongs to a different manifest")
            return existing
        if audit["pending"]:
            raise TaskError("recover the pending update before starting another")
        previous = _active_release(install_root)
        identity = {"operation_id": operation_id, "manifest_sha256": manifest_digest}
        _append(install_root, {**identity, "event": "started",
                              "prior_release": previous,
                              "target_release": _candidate_release(raw_manifest)},
                seal_tail=audit["truncated_tail"])

        checks = []

        def check(version: str) -> bool:
            observed = {"expected_version": version, "healthy": None}
            checks.append(observed)
            try:
                observed["healthy"] = healthy(version) is True
            except Exception as exc:
                observed["error_type"] = type(exc).__name__
                raise
            return observed["healthy"]

        try:
            result = _activate_locked(raw_manifest, signature, artifact, public_key,
                                      install_root, previous, platform, restart, check)
        except RollbackFailed as exc:
            outcome = {"status": "rollback_failed", "failure": exc.failure,
                       "error_type": exc.activation_error_type,
                       "rollback_error_type": exc.rollback_error_type}
        except Exception as exc:
            outcome = {"status": "failed", "failure": "before_restart",
                       "error_type": type(exc).__name__}
        else:
            outcome = {key: result[key] for key in ("status", "failure", "error_type")
                       if key in result}
        return _append(install_root, {**identity, **outcome, "event": "finished",
                                     "active_release": _active_release(install_root),
                                     "health_checks": checks})


def recover_update(
    operation_id: str, install_root: Path, *,
    observe: Callable[[], ServiceObservation],
) -> dict:
    """Close a pending start using current observations, without replaying an update."""
    _check_id(operation_id)
    with _locked_installation(install_root):
        audit = read_audit(install_root)
        if operation_id in audit["terminal"]:
            return audit["terminal"][operation_id]
        start = audit["pending"].get(operation_id)
        if start is None:
            raise TaskError("update operation was not recorded")
        active = _active_release(install_root)
        observed = observe()
        return _append(install_root, {
            "operation_id": operation_id, "manifest_sha256": start["manifest_sha256"],
            "event": "recovered", "status": "observed", "active_release": active,
            "service_version": observed.version, "service_healthy": observed.healthy,
            "pointer_matches_service": release_version(active) == observed.version,
            "historical_outcome": "unknown",
        }, seal_tail=audit["truncated_tail"])
