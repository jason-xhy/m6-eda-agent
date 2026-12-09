"""Validate signed Companion update metadata. Does not download, install, or activate releases."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from mac_companion.protocol import TaskError

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_RELEASE = re.compile(r"^companion-[0-9]+\\.[0-9]+\\.[0-9]+$")
_FILENAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
_VERSION = re.compile(r"^[0-9]+\\.[0-9]+\\.[0-9]+$")


def validate_update_manifest(raw: bytes, *, platform: str,
                              current_version: str,
                              now: datetime | None = None) -> tuple[dict, str]:
    if not isinstance(raw, bytes) or not raw or len(raw) > 32_768:
        raise TaskError("update manifest size invalid")
    digest = hashlib.sha256(raw).hexdigest()
    try:
        data = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TaskError("invalid update manifest JSON") from exc
    fields = {"schema_version", "release_id", "target", "artifact", "artifact_sha256",
              "signature", "min_updater_version", "from_versions", "healthcheck",
              "created_at", "expires_at"}
    if not isinstance(data, dict) or set(data) != fields:
        raise TaskError("update manifest fields mismatch")
    if data["schema_version"] != "1":
        raise TaskError("unsupported update manifest schema")
    if not isinstance(data["release_id"], str) or not _RELEASE.fullmatch(data["release_id"]):
        raise TaskError("invalid release_id")
    if data["target"] != platform:
        raise TaskError("update target platform mismatch")
    for key in ("artifact", "signature"):
        if not isinstance(data[key], str) or not _FILENAME.fullmatch(data[key]) or ".." in data[key]:
            raise TaskError(f"invalid {key} filename")
    if not isinstance(data["artifact_sha256"], str) or not _SHA256.fullmatch(data["artifact_sha256"]):
        raise TaskError("invalid artifact digest")
    for key in ("min_updater_version",):
        if not isinstance(data[key], str) or not _VERSION.fullmatch(data[key]):
            raise TaskError(f"invalid {key}")
    if not isinstance(data["from_versions"], list) or not data["from_versions"]:
        raise TaskError("from_versions must be a non-empty list")
    if current_version not in data["from_versions"]:
        raise TaskError("release not compatible with current version")
    if any(not isinstance(v, str) or not _VERSION.fullmatch(v) for v in data["from_versions"]):
        raise TaskError("invalid compatible version")
    if data["healthcheck"] != "companion.selftest":
        raise TaskError("unsupported healthcheck")
    try:
        created = datetime.fromisoformat(data["created_at"].replace("Z", "+00:00"))
        expires = datetime.fromisoformat(data["expires_at"].replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise TaskError("invalid release timestamp") from exc
    if created.tzinfo is None or expires.tzinfo is None:
        raise TaskError("release timestamps require timezone")
    current = now or datetime.now(timezone.utc)
    if created > current or expires <= current or expires <= created:
        raise TaskError("release is not currently valid")
    return data, digest
