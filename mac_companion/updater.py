"""Safe, verify-before-stage Companion updater primitives.

This module only verifies and stages immutable artifacts. It never activates,
restarts, changes LaunchAgents, or overwrites the running worker.
"""
from __future__ import annotations

import hashlib
import io
import os
import shutil
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

from mac_companion.protocol import TaskError
from mac_companion.update_manifest import verify_signed_manifest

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
    if not isinstance(versions_root, Path) or not versions_root.is_absolute():
        raise TaskError("versions root must be an absolute local path")
    if versions_root.is_symlink():
        raise TaskError("versions root cannot be a symlink")
    versions_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = versions_root / data["release_id"]
    if target.exists():
        raise TaskError("release already staged")
    temporary = Path(tempfile.mkdtemp(prefix=f".{data['release_id']}.", dir=versions_root))
    try:
        _extract_safe(artifact, temporary)
        os.replace(temporary, target)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return {
        "status": "staged",
        "release_id": data["release_id"],
        "manifest_sha256": manifest_digest,
        "artifact_sha256": artifact_digest,
        "signer_key_id": hashlib.sha256(public_key).hexdigest()[:16],
        "staged_path": str(target),
        "activated": False,
    }
