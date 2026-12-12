"""Local update history for one controller-owned test installation."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from uuid import UUID

from mac_companion.protocol import TaskError
from mac_companion.update_manifest import release_version
from mac_companion.updater import (
    MAX_EXPANDED_BYTES,
    RollbackFailed,
    _activate_locked,
    _active_release,
    _locked_installation,
    _publish_verified_stage,
    _switch_release,
    _verified_material,
    _version_directory,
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
    identity = {"operation_id": operation_id, "manifest_sha256": _digest(raw_manifest)}
    with _locked_installation(install_root):
        audit = read_audit(install_root)
        existing = _prior_result(audit, identity)
        if existing is not None:
            return existing
        previous = _active_release(install_root)
        return _run_logged(
            install_root, audit, identity, previous, _candidate_release(raw_manifest), healthy,
            lambda check: _activate_locked(raw_manifest, signature, artifact, public_key,
                                           install_root, previous, platform, restart, check),
        )


def _digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _prior_result(audit: dict, identity: dict) -> dict | None:
    existing = audit["terminal"].get(identity["operation_id"])
    if existing is not None:
        if existing["manifest_sha256"] != identity["manifest_sha256"]:
            raise TaskError("operation UUID belongs to a different manifest")
        if existing.get("staged_material") != identity.get("staged_material"):
            raise TaskError("operation UUID belongs to different staged material or entry point")
        return existing
    if audit["pending"]:
        raise TaskError("recover the pending update before starting another")
    return None


def _run_logged(root, audit, identity, previous, target, healthy, activate):
    _append(root, {**identity, "event": "started", "prior_release": previous,
                   "target_release": target}, seal_tail=audit["truncated_tail"])
    checks = []

    def check(version):
        observed = {"expected_version": version, "healthy": None}
        checks.append(observed)
        try:
            observed["healthy"] = healthy(version) is True
        except Exception as exc:
            observed["error_type"] = type(exc).__name__
            raise
        return observed["healthy"]

    try:
        result = activate(check)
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
    return _append(root, {**identity, **outcome, "event": "finished",
                          "active_release": _active_release(root), "health_checks": checks})


def _root_identity(root: Path) -> list:
    info = root.stat()
    return [str(root.resolve()), info.st_dev, info.st_ino]


def _stage_path(root: Path, operation_id: str) -> Path:
    return root / f".update-stage-{operation_id}.json"


def _stage_intent_path(root: Path, operation_id: str) -> Path:
    return root / f".update-stage-intent-{operation_id}.json"


def _approval_path(root: Path, operation_id: str) -> Path:
    return root / f".update-approval-{operation_id}.json"


def _write_local_record(path: Path, record: dict) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(json.dumps(record, sort_keys=True).encode())
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
            _sync_directory(path.parent)
        finally:
            temporary.unlink(missing_ok=True)


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _read_local_record(path: Path, label: str) -> tuple[dict, str]:
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise TaskError(f"invalid update {label}")
        raw = path.read_bytes()
        record = json.loads(raw)
    except FileNotFoundError as exc:
        raise TaskError(f"update {label} is missing") from exc
    except (UnicodeError, ValueError) as exc:
        raise TaskError(f"invalid update {label}") from exc
    if not isinstance(record, dict):
        raise TaskError(f"invalid update {label}")
    return record, _digest(raw)


def _staged_inventory(directory: Path, *, durable: bool = False) -> dict:
    if not stat.S_ISDIR(directory.lstat().st_mode):
        raise TaskError("invalid staged update directory")
    inventory = {}
    directories = [directory]
    remaining = MAX_EXPANDED_BYTES
    for path in sorted(directory.rglob("*")):
        info = path.lstat()
        key = path.relative_to(directory).as_posix()
        mode = stat.S_IMODE(info.st_mode)
        if stat.S_ISDIR(info.st_mode):
            inventory[key] = [mode, None]
            directories.append(path)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= remaining:
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if durable:
                    os.fsync(stream.fileno())
            inventory[key] = [mode, digest]
            remaining -= info.st_size
        else:
            raise TaskError("invalid staged update content")
    if durable:
        for path in reversed(directories):
            _sync_directory(path)
        _sync_directory(directory.parent)
    return inventory


def _material_identity(raw, signature, artifact, public_key, platform):
    return {"manifest_sha256": _digest(raw), "signature_sha256": _digest(signature),
            "artifact_sha256": _digest(artifact), "public_key_sha256": _digest(public_key),
            "platform": platform}


def _directory_identity(path: Path) -> list:
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise TaskError("invalid staged update directory")
    return [info.st_dev, info.st_ino]


def stage_update(operation_id, raw, signature, artifact, public_key, install_root, *, platform):
    """Stage inside a controller-owned root and record the exact material for approval."""
    _check_id(operation_id)
    with _locked_installation(install_root):
        previous = _active_release(install_root)
        path = _stage_path(install_root, operation_id)
        intent_path = _stage_intent_path(install_root, operation_id)
        audit = read_audit(install_root)
        if operation_id in audit["terminal"] or audit["pending"]:
            raise TaskError("stage UUID already exists or an update is pending")
        staged = _verified_material(raw, signature, artifact, public_key, platform=platform,
                                    current_version=release_version(previous))
        versions = install_root / "versions"
        target = _version_directory(versions, staged["release_id"])
        binding = {"operation_id": operation_id, "installation": _root_identity(install_root),
                   "prior_release": previous, "target_release": staged["release_id"],
                   "material": _material_identity(raw, signature, artifact, public_key, platform)}
        if path.exists() or path.is_symlink():
            record, _ = _read_local_record(path, "stage")
            if record != {**binding, "contents": _staged_inventory(target)}:
                raise TaskError("existing stage does not match the operation or contents")
            return record

        if intent_path.exists() or intent_path.is_symlink():
            intent, _ = _read_local_record(intent_path, "stage intent")
            if any(intent.get(key) != value for key, value in binding.items()):
                raise TaskError("stage intent does not match the operation or material")
        else:
            intent = None

        if target.exists() or target.is_symlink():
            if intent is None or intent.get("directory") != _directory_identity(target):
                raise TaskError("existing staged directory is not owned by this operation")
            contents = _staged_inventory(target, durable=True)
            if contents != intent.get("contents"):
                raise TaskError("staged update contents changed")
        else:
            def prepare(directory):
                prepared = {**binding, "directory": _directory_identity(directory),
                            "contents": _staged_inventory(directory, durable=True)}
                _write_local_record(intent_path, prepared)

            _publish_verified_stage(staged, artifact, versions, before_publish=prepare)
            _sync_directory(versions)
            intent, _ = _read_local_record(intent_path, "stage intent")
            contents = intent["contents"]

        binding["contents"] = contents
        _write_local_record(path, binding)
        intent_path.unlink(missing_ok=True)
        return binding


def _expiry(value):
    if not isinstance(value, str):
        raise TaskError("invalid update approval expiry")
    try:
        expires = datetime.fromisoformat(value)
    except ValueError as exc:
        raise TaskError("invalid update approval expiry") from exc
    if expires.tzinfo is None:
        raise TaskError("update approval expiry requires timezone")
    return expires


def approve_staged_update(operation_id, install_root, *, expires_at):
    """Record explicit approval from the trusted local controller's authorization boundary."""
    _check_id(operation_id)
    with _locked_installation(install_root):
        stage, stage_digest = _read_local_record(_stage_path(install_root, operation_id), "stage")
        audit = read_audit(install_root)
        if operation_id in audit["terminal"] or operation_id in audit["pending"]:
            raise TaskError("update approval already consumed")
        if stage.get("operation_id") != operation_id or stage.get("installation") != _root_identity(install_root):
            raise TaskError("update stage does not belong to this installation")
        if _expiry(expires_at) <= datetime.now(timezone.utc):
            raise TaskError("update approval expired")
        approval = {"stage_sha256": stage_digest, "expires_at": expires_at}
        _write_local_record(_approval_path(install_root, operation_id), approval)
        return approval


def resume_staged_update(operation_id, raw, signature, artifact, public_key, install_root, *,
                         platform, restart, healthy):
    """Start an approved staged update once, or return its recorded cold outcome."""
    _check_id(operation_id)
    material = _material_identity(raw, signature, artifact, public_key, platform)
    with _locked_installation(install_root):
        installation = _root_identity(install_root)
        identity = {"operation_id": operation_id, "manifest_sha256": material["manifest_sha256"],
                    "staged_material": {**material, "installation": installation}}
        audit = read_audit(install_root)
        existing = _prior_result(audit, identity)
        if existing is not None:
            return existing
        stage, stage_digest = _read_local_record(_stage_path(install_root, operation_id), "stage")
        approval, _ = _read_local_record(_approval_path(install_root, operation_id), "approval")
        if approval.get("stage_sha256") != stage_digest:
            raise TaskError("update approval does not match the stage")
        expires = _expiry(approval.get("expires_at"))
        previous = _active_release(install_root)
        if stage.get("operation_id") != operation_id or stage.get("installation") != installation:
            raise TaskError("update stage does not belong to this installation")
        if stage.get("prior_release") != previous:
            raise TaskError("staged update prior release changed")
        if stage.get("material") != material:
            raise TaskError("staged update signed material changed")
        staged = _verified_material(raw, signature, artifact, public_key, platform=platform,
                                    current_version=release_version(previous))
        release = staged["release_id"]
        if stage.get("target_release") != release:
            raise TaskError("staged update target release changed")
        directory = install_root / "versions" / release
        try:
            inventory = _staged_inventory(directory)
        except FileNotFoundError as exc:
            raise TaskError("staged update contents are missing") from exc
        if stage.get("contents") != inventory:
            raise TaskError("staged update contents changed")
        if expires <= datetime.now(timezone.utc):
            raise TaskError("update approval expired")
        staged["staged_path"] = str(directory)

        def activate(check):
            if check(release_version(previous)) is not True:
                raise TaskError("previous release is not healthy")
            return _switch_release(staged, install_root, previous, restart, check)

        return _run_logged(install_root, audit, identity, previous, release, healthy, activate)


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
            **({"staged_material": start["staged_material"]} if "staged_material" in start else {}),
            "event": "recovered", "status": "observed", "active_release": active,
            "service_version": observed.version, "service_healthy": observed.healthy,
            "pointer_matches_service": release_version(active) == observed.version,
            "historical_outcome": "unknown",
        }, seal_tail=audit["truncated_tail"])
