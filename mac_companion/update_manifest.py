"""Validate and cryptographically verify Companion update manifests."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from mac_companion.protocol import TaskError

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_RELEASE = re.compile(r"^companion-([0-9]+\.[0-9]+\.[0-9]+)$")
_FILENAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
_VERSION = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise TaskError("duplicate update manifest key")
        result[key] = value
    return result


def _version_tuple(value: str) -> tuple[int, int, int]:
    if not isinstance(value, str) or not _VERSION.fullmatch(value):
        raise TaskError("invalid semantic version")
    return tuple(int(part) for part in value.split("."))


def release_version(release_id: str) -> str:
    """Return the version in a Companion release identifier."""
    match = _RELEASE.fullmatch(release_id) if isinstance(release_id, str) else None
    if match is None:
        raise TaskError("invalid release_id")
    return match.group(1)


def canonical_manifest(data: dict) -> bytes:
    try:
        return json.dumps(data, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise TaskError("update manifest is not canonical JSON data") from exc


def validate_update_manifest(raw: bytes, *, platform: str,
                              current_version: str,
                              updater_version: str = "0.1.0",
                              now: datetime | None = None) -> tuple[dict, str]:
    if not isinstance(raw, bytes) or not raw or len(raw) > 32_768:
        raise TaskError("update manifest size invalid")
    digest = hashlib.sha256(raw).hexdigest()
    try:
        data = json.loads(raw, object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TaskError("invalid update manifest JSON") from exc
    fields = {"schema_version", "release_id", "target", "artifact", "artifact_sha256",
              "signature", "min_updater_version", "from_versions", "healthcheck",
              "created_at", "expires_at"}
    if not isinstance(data, dict) or set(data) != fields:
        raise TaskError("update manifest fields mismatch")
    if data["schema_version"] != "1":
        raise TaskError("unsupported update manifest schema")
    target_version = _version_tuple(release_version(data["release_id"]))
    current = _version_tuple(current_version)
    if target_version <= current:
        raise TaskError("release is not newer than installed version")
    if not isinstance(data["target"], str) or data["target"] != platform:
        raise TaskError("update target platform mismatch")
    for key in ("artifact", "signature"):
        if not isinstance(data[key], str) or not _FILENAME.fullmatch(data[key]) or ".." in data[key]:
            raise TaskError(f"invalid {key} filename")
    if not isinstance(data["artifact_sha256"], str) or not _SHA256.fullmatch(data["artifact_sha256"]):
        raise TaskError("invalid artifact digest")
    if _version_tuple(data["min_updater_version"]) > _version_tuple(updater_version):
        raise TaskError("updater version is too old")
    versions = data["from_versions"]
    if not isinstance(versions, list) or not versions:
        raise TaskError("from_versions must be a non-empty list")
    if any(not isinstance(v, str) or not _VERSION.fullmatch(v) for v in versions):
        raise TaskError("invalid compatible version")
    if len(versions) != len(set(versions)):
        raise TaskError("duplicate compatible version")
    if current_version not in versions:
        raise TaskError("release not compatible with current version")
    if data["healthcheck"] != "companion.selftest":
        raise TaskError("unsupported healthcheck")
    for key in ("created_at", "expires_at"):
        if not isinstance(data[key], str):
            raise TaskError("release timestamps must be ISO-8601 strings")
    try:
        created = datetime.fromisoformat(data["created_at"].replace("Z", "+00:00"))
        expires = datetime.fromisoformat(data["expires_at"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise TaskError("invalid release timestamp") from exc
    if created.tzinfo is None or expires.tzinfo is None:
        raise TaskError("release timestamps require timezone")
    current_time = now or datetime.now(timezone.utc)
    if created > current_time or expires <= current_time or expires <= created:
        raise TaskError("release is not currently valid")
    return data, digest


def verify_signed_manifest(raw: bytes, signature: bytes, public_key: bytes, *,
                           platform: str, current_version: str,
                           updater_version: str = "0.1.0",
                           now: datetime | None = None) -> tuple[dict, str]:
    """Verify canonical manifest bytes using a locally pinned Ed25519 public key."""
    data, digest = validate_update_manifest(
        raw, platform=platform, current_version=current_version,
        updater_version=updater_version, now=now,
    )
    if raw != canonical_manifest(data):
        raise TaskError("update manifest is not in canonical encoding")
    if not isinstance(public_key, bytes) or len(public_key) != 32:
        raise TaskError("invalid pinned Ed25519 public key")
    if not isinstance(signature, bytes) or len(signature) != 64:
        raise TaskError("invalid Ed25519 signature length")
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, raw)
    except ImportError as exc:
        raise TaskError("cryptography package required for update signature verification") from exc
    except Exception as exc:
        raise TaskError("update manifest signature verification failed") from exc
    return data, digest
