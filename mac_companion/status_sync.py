"""Publish sanitized Mac watchdog observations, separately from local timing.

The fixed private control repository receives a status mirror, not authority to
change local state. No task is run, no model is called, no raw output is sent.
"""
from __future__ import annotations

import argparse
import base64
import json
import math
import re
import signal
import threading
import time
from pathlib import Path

from mac_companion.cloud_probe import BRANCH, REPO, ProbeError, github, verify_control

STATUS_PATH = "status/mac-runtime.json"
_MAX_BYTES = 8192
_TASK_STATES = (
    "waiting_approval", "queued", "ready", "running", "awaiting_evaluation",
    "interrupted", "blocked", "completed", "failed", "cancelled",
)
_MESSAGE_STATES = ("pending", "sending", "retry_wait", "delivered", "failed", "unknown")
_COUNT_FIELDS = (
    "running_without_progress", "overdue_ready", "overdue_evaluation",
    "newly_interrupted_tasks", "newly_unknown_messages",
)
_FIELDS = {"schema_version", "observed_at", "heartbeat_timeout_seconds",
           "progress_timeout_seconds", "task_counts", "message_counts", "workers",
           "automatic_replay", *_COUNT_FIELDS}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProbeError("duplicate status key")
        result[key] = value
    return result


def _valid_count(value):
    return type(value) is int and 0 <= value <= 1_000_000_000


def validate_snapshot(raw: bytes) -> dict:
    """Exact schema: counts, timestamps, fixed enumerations only."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= _MAX_BYTES:
        raise ProbeError("invalid snapshot size")
    try:
        data = json.loads(raw, object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ProbeError("invalid snapshot JSON") from exc
    if (not isinstance(data, dict) or set(data) != _FIELDS
            or data["schema_version"] != "1" or data["automatic_replay"] is not False):
        raise ProbeError("invalid snapshot schema")
    stamp = data["observed_at"]
    if type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp < 0:
        raise ProbeError("invalid observation timestamp")
    for key in ("heartbeat_timeout_seconds", "progress_timeout_seconds"):
        if type(data[key]) is not int or not 10 <= data[key] <= 86_400:
            raise ProbeError("invalid timeout")
    for key in _COUNT_FIELDS:
        if not _valid_count(data[key]):
            raise ProbeError("invalid count")
    for key, names in (("task_counts", _TASK_STATES), ("message_counts", _MESSAGE_STATES)):
        counts = data[key]
        if (not isinstance(counts, dict) or set(counts) != set(names)
                or not all(_valid_count(v) for v in counts.values())):
            raise ProbeError("invalid state counts")
    workers = data["workers"]
    if not isinstance(workers, dict) or set(workers) != {"daemon-a", "daemon-b"}:
        raise ProbeError("invalid worker observations")
    for observation in workers.values():
        if not isinstance(observation, dict) or set(observation) != {"phase", "freshness"}:
            raise ProbeError("invalid worker observation")
        phase, freshness = observation["phase"], observation["freshness"]
        if phase == "unobserved":
            if freshness != "unknown":
                raise ProbeError("invalid unobserved worker")
        elif (phase not in ("polling", "idle", "degraded", "stopped", "intake_complete")
              or freshness not in ("recent", "stale", "clock_anomaly")):
            raise ProbeError("invalid worker state")
    return data


def _read_local(path: Path) -> dict:
    with path.open("rb") as handle:
        return validate_snapshot(handle.read(_MAX_BYTES + 1))


def _matching_entry(listing, path):
    if not isinstance(listing, list):
        raise ProbeError("invalid control repository listing")
    matches = [item for item in listing if isinstance(item, dict) and item.get("path") == path]
    if len(matches) > 1:
        raise ProbeError("ambiguous status path")
    return matches[0] if matches else None


def _read_remote(github_call):
    root = github_call("GET", f"repos/{REPO}/contents?ref={BRANCH}")
    directory = _matching_entry(root, "status")
    if directory is None:
        return None
    if directory.get("type") != "dir":
        raise ProbeError("status path is not a directory")
    listing = github_call("GET", f"repos/{REPO}/contents/status?ref={BRANCH}")
    entry = _matching_entry(listing, STATUS_PATH)
    if entry is None:
        return None
    if entry.get("type") != "file":
        raise ProbeError("status entry is not a file")
    value = github_call("GET", f"repos/{REPO}/contents/{STATUS_PATH}?ref={BRANCH}")
    if (not isinstance(value, dict) or value.get("type") != "file"
            or value.get("path") != STATUS_PATH or value.get("encoding") != "base64"
            or not isinstance(value.get("sha"), str)
            or not re.fullmatch(r"[0-9a-f]{40}", value["sha"])
            or value["sha"] != entry.get("sha")
            or type(value.get("size")) is not int or not 0 < value["size"] <= _MAX_BYTES):
        raise ProbeError("invalid or changed remote status metadata")
    try:
        raw = base64.b64decode("".join(value["content"].split()), validate=True)
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ProbeError("invalid remote snapshot encoding") from exc
    if len(raw) != value["size"]:
        raise ProbeError("remote snapshot size mismatch")
    return {"sha": value["sha"], "raw": raw, "data": validate_snapshot(raw)}


def publish_snapshot(path: Path, *, github_call=github, now: float | None = None) -> dict:
    """Publish one fresh observation; refuse stale or conflicting updates."""
    data = _read_local(path)
    stamp = time.time() if now is None else now
    if type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp < 0:
        raise ProbeError("invalid current time")
    age = stamp - data["observed_at"]
    if not -30 <= age <= 600:
        raise ProbeError("local snapshot stale or clock out of range")
    raw = (json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()
    verify_control(github_call)
    old = _read_remote(github_call)
    if old is not None:
        if old["raw"] == raw:
            return {"status": "unchanged", "observed_at": data["observed_at"]}
        if old["data"]["observed_at"] >= data["observed_at"]:
            raise ProbeError("remote observation is newer or conflicting")
    body = {"message": "status: mirror Mac factory observation",
            "content": base64.b64encode(raw).decode(), "branch": BRANCH}
    if old is not None:
        body["sha"] = old["sha"]
    # One PUT only. On missing acknowledgement, inspect the fixed file instead
    # of resending. The SHA in an update is an optimistic concurrency guard.
    try:
        github_call("PUT", f"repos/{REPO}/contents/{STATUS_PATH}", body)
    except ProbeError:
        pass
    verified = _read_remote(github_call)
    if verified is None or verified["raw"] != raw:
        raise ProbeError("status publication not verified")
    return {"status": "published", "observed_at": data["observed_at"]}


def main() -> int:
    default = Path.home() / "Library" / "Application Support" / "M6 EDA Agent" / "runtime-status.json"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--status-file", type=Path, default=default)
    parser.add_argument("--interval", type=int, help="opt-in foreground polling, 60–3600 seconds")
    args = parser.parse_args()
    if args.interval is not None and not 60 <= args.interval <= 3600:
        parser.error("interval must be 60–3600 seconds")
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    while not stop.is_set():
        try:
            outcome = publish_snapshot(args.status_file.expanduser())
            print(json.dumps(outcome, sort_keys=True), flush=True)
            code = 0
        except Exception as exc:
            print(json.dumps({"status": "blocked", "error_type": type(exc).__name__}),
                  flush=True)
            code = 2
        if args.interval is None:
            return code
        stop.wait(args.interval)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
