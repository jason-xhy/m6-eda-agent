"""Verify and stage immutable artifacts for a trusted local update controller."""
from __future__ import annotations

import fcntl
import hashlib
import io
import os
import shutil
import tarfile
import tempfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Callable

from mac_companion.protocol import TaskError
from mac_companion.update_manifest import release_version, verify_signed_manifest

MAX_ARTIFACT_BYTES = 20 * 1024 * 1024
MAX_ARCHIVE_FILES = 512
MAX_EXPANDED_BYTES = 50 * 1024 * 1024


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_members(archive: tarfile.TarFile):
    members = archive.getmembers()
    if not members or len(members) > MAX_ARCHIVE_FILES:
        raise TaskError("update archive file count invalid")
    total = 0
    seen = set()
    for member in members:
        name = member.name
        if not isinstance(name, str) or not name or "\\" in name or "\x00" in name or "//" in name:
            raise TaskError("invalid archive path")
        path = PurePosixPath(name)
        if path.is_absolute() or any(part in ("..", ".") for part in path.parts):
            raise TaskError("archive path traversal rejected")
        if not path.parts or path.parts[0] != "worker":
            raise TaskError("archive contains an unexpected top-level path")
        normalized = str(path)
        if normalized in seen:
            raise TaskError("duplicate archive path")
        seen.add(normalized)
        if member.issym() or member.islnk() or member.isdev() or member.isfifo():
            raise TaskError("archive links and special files are forbidden")
        if not (member.isdir() or member.isfile()):
            raise TaskError("unsupported archive entry type")
        if member.isfile():
            if member.size < 0:
                raise TaskError("invalid archive member size")
            total += member.size
            if total > MAX_EXPANDED_BYTES:
                raise TaskError("expanded update archive exceeds size limit")
    return members


def _extract_safe(artifact: bytes, destination: Path) -> None:
    try:
        archive = tarfile.open(fileobj=io.BytesIO(artifact), mode="r:gz")
    except (tarfile.TarError, OSError) as exc:
        raise TaskError("invalid update archive") from exc
    with archive:
        members = _safe_members(archive)
        for member in members:
            relative = PurePosixPath(member.name)
            target = destination.joinpath(*relative.parts)
            resolved = target.resolve()
            if destination.resolve() not in resolved.parents and resolved != destination.resolve():
                raise TaskError("archive extraction escaped staging directory")
            if member.isdir():
                target.mkdir(mode=0o700, parents=True, exist_ok=True)
                continue
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise TaskError("archive member could not be read")
            with source, target.open("xb") as output:
                remaining = member.size
                while remaining:
                    chunk = source.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise TaskError("truncated archive member")
                    output.write(chunk)
                    remaining -= len(chunk)
                if source.read(1):
                    raise TaskError("archive member size mismatch")
            target.chmod(0o700 if member.mode & 0o111 else 0o600)
    worker_root = destination / "worker"
    if not worker_root.is_dir() or not any(worker_root.iterdir()):
        raise TaskError("update archive has no worker payload")


def stage_signed_update(
    raw_manifest: bytes,
    signature: bytes,
    artifact: bytes,
    public_key: bytes,
    versions_root: Path,
    *,
    platform: str,
    current_version: str,
    updater_version: str = "0.1.0",
) -> dict:
    """Verify signer and artifact, then atomically stage into a versioned directory."""
    staged = _verified_material(
        raw_manifest, signature, artifact, public_key,
        platform=platform, current_version=current_version, updater_version=updater_version,
    )
    return _publish_verified_stage(staged, artifact, versions_root)


def _version_directory(versions_root: Path, release_id: str) -> Path:
    if not isinstance(versions_root, Path) or not versions_root.is_absolute():
        raise TaskError("versions root must be an absolute local path")
    if versions_root.is_symlink():
        raise TaskError("versions root cannot be a symlink")
    return versions_root / release_id


def _publish_verified_stage(staged, artifact, versions_root, *, before_publish=None):
    target = _version_directory(versions_root, staged["release_id"])
    versions_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.exists():
        raise TaskError("release already staged")
    temporary = Path(tempfile.mkdtemp(prefix=f".{staged['release_id']}.", dir=versions_root))
    try:
        _extract_safe(artifact, temporary)
        if before_publish is not None:
            before_publish(temporary)
        os.replace(temporary, target)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return {**staged, "staged_path": str(target)}


def _verified_material(raw_manifest, signature, artifact, public_key, *,
                       platform, current_version, updater_version="0.1.0"):
    data, manifest_digest = verify_signed_manifest(
        raw_manifest, signature, public_key,
        platform=platform, current_version=current_version,
        updater_version=updater_version,
    )
    if not isinstance(artifact, bytes) or not artifact or len(artifact) > MAX_ARTIFACT_BYTES:
        raise TaskError("update artifact size invalid")
    artifact_digest = _sha(artifact)
    if artifact_digest != data["artifact_sha256"]:
        raise TaskError("update artifact digest mismatch")
    return {
        "status": "staged",
        "release_id": data["release_id"],
        "manifest_sha256": manifest_digest,
        "artifact_sha256": artifact_digest,
        "signer_key_id": hashlib.sha256(public_key).hexdigest()[:16],
        "activated": False,
    }


def _write_active(pointer: Path, release_id: str) -> None:
    with tempfile.NamedTemporaryFile(mode="w", dir=pointer.parent, delete=False) as stream:
        pending = Path(stream.name)
        try:
            stream.write(release_id + "\n")
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(pending, pointer)
        finally:
            pending.unlink(missing_ok=True)


class RollbackFailed(TaskError):
    def __init__(self, failure: str, activation_error: Exception, rollback_error: Exception):
        super().__init__(f"update {failure}, then rollback failed")
        self.failure = failure
        self.activation_error_type = type(activation_error).__name__
        self.rollback_error_type = type(rollback_error).__name__


@contextmanager
def _locked_installation(install_root: Path):
    if not install_root.is_absolute() or install_root.is_symlink() or not install_root.is_dir():
        raise TaskError("update requires an existing absolute installation directory")
    with (install_root / ".update.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _active_release(install_root: Path) -> str:
    pointer = install_root / "active"
    versions = install_root / "versions"
    if pointer.is_symlink() or not pointer.is_file() or versions.is_symlink():
        raise TaskError("active update installation is invalid")
    previous = pointer.read_text().strip()
    try:
        release_version(previous)
    except TaskError as exc:
        raise TaskError("previous release is unavailable") from exc
    if (versions / previous).is_symlink() or not (versions / previous).is_dir():
        raise TaskError("previous release is unavailable")
    return previous


def stage_and_activate_local(
    raw_manifest: bytes,
    signature: bytes,
    artifact: bytes,
    public_key: bytes,
    install_root: Path,
    *,
    platform: str,
    restart: Callable[[], None],
    healthy: Callable[[str], bool],
) -> dict:
    """Stage then activate within a dedicated, controller-owned test root.

    The local controller supplies the pinned key and fixed service callbacks.
    The restart callback reads the active pointer and raises on start failure.
    The health callback checks the expected running version within its own
    bounded timeout. No manifest field selects a callback or command.
    """
    with _locked_installation(install_root):
        return _activate_locked(raw_manifest, signature, artifact, public_key, install_root,
                                _active_release(install_root), platform, restart, healthy)


def _activate_locked(raw_manifest, signature, artifact, public_key, install_root,
                     previous, platform, restart, healthy):
    versions = install_root / "versions"
    previous_version = release_version(previous)
    if healthy(previous_version) is not True:
        raise TaskError("previous release is not healthy")

    staged = stage_signed_update(
        raw_manifest, signature, artifact, public_key, versions,
        platform=platform, current_version=previous_version,
    )
    return _switch_release(staged, install_root, previous, restart, healthy)


def _switch_release(staged, install_root, previous, restart, healthy):
    pointer = install_root / "active"
    previous_version = release_version(previous)
    release = staged["release_id"]
    _write_active(pointer, release)
    failure = "restart_failed"
    try:
        restart()
        failure = "unhealthy"
        if healthy(release_version(release)) is not True:
            raise TaskError("candidate failed health check")
    except Exception as activation_error:
        try:
            _write_active(pointer, previous)
            restart()
            if healthy(previous_version) is not True:
                raise TaskError("previous release failed health check after restart")
        except Exception as rollback_error:
            raise RollbackFailed(failure, activation_error, rollback_error) from rollback_error
        return {**staged, "status": "rolled_back", "active_release": previous,
                "failure": failure, "error_type": type(activation_error).__name__}
    return {**staged, "status": "activated", "activated": True, "active_release": release}
