"""Foreground-capable, allowlisted GitHub inbox daemon for Mac Companion A.

No LaunchAgent is installed by this module. Run it explicitly in the logged-in
user session. It never executes arbitrary commands or EDA project operations.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import os
import re
import signal
import threading
import time
from pathlib import Path
from urllib.parse import quote

from mac_companion.cloud_probe import (
    REPO, BRANCH, ACTOR, ProbeError, github, verify_control, run_once,
    recover_executed_result,
)
from mac_companion.runner import _ledger_states
from mac_companion.supervisor import record_worker_heartbeat

_TASK_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,79}\.json$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
_LOG = logging.getLogger("m6.mac_companion.daemon")


def _task_commits(task_id: str, github_call=github) -> tuple[str, str]:
    path = f"inbox/a/{task_id}.json"
    commits = github_call(
        "GET",
        f"repos/{REPO}/commits?path={quote(path, safe='/')}&per_page=1&sha={quote(BRANCH, safe='')}",
    )
    if not isinstance(commits, list) or not commits:
        raise ProbeError("task source commit not found")
    source = commits[0]
    commit = source.get("sha")
    author = source.get("author") or {}
    committer = source.get("committer") or {}
    if not isinstance(commit, str) or not _SHA.fullmatch(commit):
        raise ProbeError("invalid task source commit")
    if author.get("login") != ACTOR or committer.get("login") != ACTOR:
        raise ProbeError("task commit is not authored and committed by the trusted actor")
    return path, commit


def discover_pending(github_call=github, *, max_tasks: int = 10,
                     skip_task_ids: set[str] | None = None) -> list[dict]:
    """Discover trusted task pins from the private inbox; does not execute them."""
    if type(max_tasks) is not int or not 1 <= max_tasks <= 50:
        raise ValueError("max_tasks must be between 1 and 50")
    verify_control(github_call)
    listing = github_call(
        "GET", f"repos/{REPO}/contents/inbox/a?ref={quote(BRANCH, safe='')}"
    )
    if listing is None:
        return []
    if not isinstance(listing, list):
        raise ProbeError("A inbox is not a directory")
    skipped = skip_task_ids or set()
    items = [
        item for item in listing
        if isinstance(item, dict) and item.get("type") == "file"
        and isinstance(item.get("name"), str) and _TASK_NAME.fullmatch(item["name"])
        and item["name"][:-5] not in skipped
    ]
    items.sort(key=lambda item: item["name"])
    if len(items) > max_tasks:
        raise ProbeError("too many pending A tasks; reduce inbox batch size")

    discovered = []
    for item in items:
        task_id = item["name"][:-5]
        path, commit = _task_commits(task_id, github_call)
        if item.get("path") != path:
            raise ProbeError("unexpected task file path")
        metadata = github_call(
            "GET", f"repos/{REPO}/contents/{path}?ref={quote(commit, safe='')}"
        )
        if (not isinstance(metadata, dict) or metadata.get("type") != "file"
                or metadata.get("path") != path or metadata.get("encoding") != "base64"
                or type(metadata.get("size")) is not int
                or not 0 < metadata["size"] <= 16_384):
            raise ProbeError("invalid task file metadata")
        try:
            raw = base64.b64decode("".join(metadata["content"].split()), validate=True)
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise ProbeError("invalid task encoding") from exc
        if len(raw) != metadata["size"]:
            raise ProbeError("task size mismatch")
        digest = hashlib.sha256(raw).hexdigest()
        discovered.append({
            "task_id": task_id, "commit": commit, "sha256": digest,
        })
    return discovered


def poll_once(state: Path, *, github_call=github, max_tasks: int = 10) -> dict:
    if type(max_tasks) is not int or not 1 <= max_tasks <= 50:
        raise ValueError("max_tasks must be between 1 and 50")
    ledger = state / "ledger.sqlite3"
    states = _ledger_states(ledger)
    skip_ids = {task_id for task_id, status in states.items()
                if status in {"published", "completed", "claimed", "executed",
                              "publish_ready", "publish_unknown"}}
    published, duplicates = [], []
    blocked = [{"task_id": task_id, "error_type": "TaskRecoveryRequired"}
               for task_id, status in states.items() if status == "claimed"]
    # Drain bounded local outbox work independently of cloud inbox availability.
    recovery_ids = sorted(task_id for task_id, status in states.items()
                          if status in {"executed", "publish_ready", "publish_unknown"})[:max_tasks]
    for task_id in recovery_ids:
        try:
            result = recover_executed_result(state, task_id, github_call=github_call)
            if result is not None:
                published.append({"task_id": task_id, "operation": result["operation"],
                                  "execution_status": result["execution_status"]})
        except Exception as exc:
            blocked.append({"task_id": task_id, "error_type": type(exc).__name__})
    remaining = max_tasks - len(recovery_ids)
    discovery_error = None
    try:
        pins = (discover_pending(github_call, max_tasks=remaining, skip_task_ids=skip_ids)
                if remaining else [])
    except (ProbeError, OSError) as exc:
        # Recovery above may have already committed a verified publication.
        # Preserve that evidence even when independent inbox discovery fails.
        discovery_error = {"error_type": type(exc).__name__}
        pins = []
    for pin in pins:
        try:
            result = run_once(
                pin["task_id"], pin["commit"], pin["sha256"], state,
                github_call=github_call,
            )
            published.append({
                "task_id": pin["task_id"],
                "operation": result["operation"],
                "execution_status": result["execution_status"],
            })
        except Exception as exc:
            message = str(exc)
            if "already claimed or processed" in message:
                duplicates.append(pin["task_id"])
            else:
                # Never upload arbitrary exception text from the local runtime.
                blocked.append({
                    "task_id": pin["task_id"],
                    "error_type": type(exc).__name__,
                })
    summary = {
        "status": "partial" if blocked or discovery_error else "ok",
        "discovered": len(pins) + len(skip_ids),
        "published": published,
        "duplicates": duplicates,
        "blocked": blocked,
    }
    if discovery_error is not None:
        summary["discovery_error"] = discovery_error
    return summary


def run_forever(state: Path, *, interval: int = 30, max_tasks: int = 10,
                stop: threading.Event | None = None, poll=poll_once,
                supervisor_db: Path | None = None) -> None:
    if type(interval) is not int or not 10 <= interval <= 3600:
        raise ValueError("interval must be between 10 and 3600 seconds")
    event = stop or threading.Event()
    def observed(phase):
        if supervisor_db is not None:
            try:
                record_worker_heartbeat(supervisor_db, worker="daemon-a", phase=phase)
            except Exception as exc:
                _LOG.error("heartbeat unavailable error_type=%s", type(exc).__name__)

    try:
        while not event.is_set():
            observed("polling")
            try:
                summary = poll(state, max_tasks=max_tasks)
                _LOG.info(
                    "poll complete discovered=%d published=%d duplicates=%d blocked=%d",
                    summary.get("discovered", 0), len(summary.get("published", [])),
                    len(summary.get("duplicates", [])), len(summary.get("blocked", [])),
                )
                if summary.get("discovery_error"):
                    _LOG.warning("inbox discovery blocked error_type=%s",
                                 summary["discovery_error"]["error_type"])
                observed("idle" if summary.get("status") == "ok" else "degraded")
            except Exception as exc:
                _LOG.error("poll blocked error_type=%s", type(exc).__name__)
                observed("degraded")
            event.wait(interval)
    finally:
        observed("stopped")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="poll once and exit")
    parser.add_argument("--interval", type=int, default=30)
    parser.add_argument("--max-tasks", type=int, default=10)
    parser.add_argument("--supervisor-db", type=Path, default=None,
                        help="optional shared local F003 heartbeat database")
    args = parser.parse_args()
    # Share the one-shot cloud-probe ledger so previously completed tasks are not replayed.
    state = Path.home() / "Library" / "Application Support" / "M6 EDA Agent" / "cloud-probe"
    if args.once:
        try:
            print(json.dumps(poll_once(state, max_tasks=args.max_tasks), sort_keys=True))
            return 0
        except Exception as exc:
            print(json.dumps({"status": "blocked", "error_type": type(exc).__name__}))
            return 2
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    db = args.supervisor_db
    if db is None and os.environ.get("M6_SUPERVISOR_DB"):
        db = Path(os.environ["M6_SUPERVISOR_DB"]).expanduser()
    run_forever(state, interval=args.interval, max_tasks=args.max_tasks, stop=stop,
                supervisor_db=db.expanduser() if db is not None else None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
