"""Local F003/F002 timeout supervisor, independent of AI and network access.

No task dispatch, process restart, model call, or cloud write occurs here.
A tick uses existing state stores and emits a sanitized local status snapshot.
"""
from __future__ import annotations

import argparse
from functools import partial
import json
import math
import os
import signal
import sqlite3
import stat
import threading
import time
from pathlib import Path

from mac_companion.delivery import delivery_summary, recover_expired_sends
from mac_companion.runner import _atomic_json
from mac_companion.f006_local_anchor import LocalAnchor
from mac_companion.f006_sources import _utc
from mac_companion.f006_watchdog_owner import WatchdogOwner
from mac_companion.supervisor import _runtime_scan, recover_expired_tasks


def tick(supervisor_db: Path, delivery_db: Path, status_path: Path, *,
         now: float | None = None, heartbeat_timeout: int = 180,
         progress_timeout: int = 900, publish_v2=None, publish_scan=None) -> dict:
    stamp = time.time() if now is None else now
    if type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp < 0:
        raise ValueError("invalid watchdog timestamp")
    for value in (heartbeat_timeout, progress_timeout):
        if type(value) is not int or not 10 <= value <= 86_400:
            raise ValueError("watchdog timeout out of range")
    if len({p.resolve() for p in (supervisor_db, delivery_db, status_path)}) != 3:
        raise ValueError("state stores and snapshot must be distinct")
    status_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if stat.S_IMODE(status_path.parent.stat().st_mode) & 0o077:
        raise ValueError("watchdog state directory must be private (0700)")
    # Each transition commits atomically in its owning state store.
    # These independent stores are intentionally not a cross-DB transaction:
    # a crash between them is safe because expiration is idempotent.
    expired_tasks = recover_expired_tasks(supervisor_db, now=stamp)
    expired_sends = recover_expired_sends(delivery_db, now=stamp)
    state, heartbeats = _runtime_scan(supervisor_db, now=stamp,
                                     heartbeat_timeout=heartbeat_timeout,
                                     progress_timeout=progress_timeout)
    messages = delivery_summary(delivery_db)
    snapshot = {
        "schema_version": "1", "observed_at": stamp,
        "heartbeat_timeout_seconds": heartbeat_timeout,
        "progress_timeout_seconds": progress_timeout,
        **state, "message_counts": messages,
        "newly_interrupted_tasks": len(expired_tasks),
        "newly_unknown_messages": len(expired_sends),
        "automatic_replay": False,
    }
    _atomic_json(status_path, snapshot)
    if publish_v2 is not None:
        publish_v2(snapshot)
    if publish_scan is not None:
        publish_scan(snapshot, heartbeats)
    return snapshot


def run_forever(supervisor_db: Path, delivery_db: Path, status_path: Path, *,
                interval: int = 30, heartbeat_timeout: int = 180,
                progress_timeout: int = 900, stop: threading.Event | None = None,
                scan=tick) -> None:
    if type(interval) is not int or not 10 <= interval <= 3600:
        raise ValueError("watchdog interval out of range")
    event = stop or threading.Event()
    while not event.is_set():
        try:
            summary = scan(supervisor_db, delivery_db, status_path,
                           heartbeat_timeout=heartbeat_timeout,
                           progress_timeout=progress_timeout)
            print(json.dumps(summary, sort_keys=True), flush=True)
        except Exception as exc:
            # Do not leak local paths or task contents through diagnostics.
            print(json.dumps({"status": "blocked", "error_type": type(exc).__name__}),
                  flush=True)
        event.wait(interval)


def _v2_publisher(config, paths):
    publication, authority = (Path(config[key]).resolve(strict=True)
                              for key in ("publication", "authority"))
    if (publication.is_relative_to(authority) or authority.is_relative_to(publication)
            or any(path.resolve().is_relative_to(directory)
                   for path in paths for directory in (publication, authority))):
        raise ValueError("watchdog state directories must be separate")
    anchor = LocalAnchor(authority)
    owner = WatchdogOwner(publication, config["device"], config["stream"], config["project"],
                          config["publisher"], frozenset(config["members"]), anchor)
    owner.check_directory()
    anchor.reconcile(publication)
    session = owner.start()

    def publish(snapshot, heartbeats):
        workers = [
            {"worker_id": worker, "phase": observation["phase"],
             "raw_freshness": observation["freshness"],
             "heartbeat_at": _utc(heartbeats[worker]) if worker in heartbeats else None}
            for worker, observation in snapshot["workers"].items() if worker in owner.members
        ]
        anchor.reconcile(publication)
        owner.publish(session, _utc(snapshot["observed_at"]), workers)

    return publish


def main(argv=None) -> int:
    root = Path.home() / "Library" / "Application Support" / "M6 EDA Agent"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=30)
    parser.add_argument("--heartbeat-timeout", type=int, default=180)
    parser.add_argument("--progress-timeout", type=int, default=900)
    parser.add_argument("--supervisor-db", type=Path,
                        default=Path(os.environ.get("M6_SUPERVISOR_DB", str(root / "supervisor.sqlite3"))))
    parser.add_argument("--delivery-db", type=Path,
                        default=Path(os.environ.get("M6_DELIVERY_DB", str(root / "delivery.sqlite3"))))
    parser.add_argument("--status-file", type=Path, default=root / "runtime-status.json")
    parser.add_argument("--f006-local-config", type=Path,
                        help="Opt-in local owner registration for v2 publication")
    args = parser.parse_args(argv)
    paths = (args.supervisor_db.expanduser(), args.delivery_db.expanduser(),
             args.status_file.expanduser())
    options = {"heartbeat_timeout": args.heartbeat_timeout,
               "progress_timeout": args.progress_timeout}
    scan = tick
    if args.f006_local_config is not None:
        try:
            config = json.loads(args.f006_local_config.read_bytes())
            scan = partial(tick, publish_scan=_v2_publisher(config, paths))
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
            print(json.dumps({"status": "blocked", "error_type": type(exc).__name__}), flush=True)
            return 2
    if args.once:
        try:
            print(json.dumps(scan(*paths, **options), sort_keys=True), flush=True)
            return 0
        except Exception as exc:
            print(json.dumps({"status": "blocked", "error_type": type(exc).__name__}), flush=True)
            return 2
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    run_forever(*paths, interval=args.interval, stop=stop, scan=scan, **options)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
