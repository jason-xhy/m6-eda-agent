"""Foreground D004 inbox poll worker. It only imports declarative tasks into F003."""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Callable

from mac_orchestrator.poll_once import run_once

LOG = logging.getLogger("m6.daemon_b")


def run_forever(*, supervisor_db: Path, stop: threading.Event,
                interval: int = 30, max_interval: int = 300,
                poll_once_fn: Callable[..., dict] = run_once) -> None:
    """Poll with bounded backoff; expected inbox failures never terminate A/Watchdog."""
    if not isinstance(supervisor_db, Path):
        raise ValueError("supervisor_db must be a Path")
    if not isinstance(stop, threading.Event):
        raise ValueError("stop must be a threading.Event")
    if type(interval) is not int or not 10 <= interval <= 3600:
        raise ValueError("interval must be between 10 and 3600 seconds")
    if type(max_interval) is not int or not interval <= max_interval <= 3600:
        raise ValueError("max_interval must be between interval and 3600 seconds")

    delay = interval
    while not stop.is_set():
        result = poll_once_fn(supervisor_db=supervisor_db)
        if (not isinstance(result, dict) or result.get("schema_version") != "1"
                or result.get("status") != "ok"):
            error_type = result.get("error_type", "InvalidPollResult") if isinstance(result, dict) else "InvalidPollResult"
            LOG.warning("inbox poll degraded error_type=%s retry_in=%s", error_type, delay)
            delay = min(max_interval, max(interval, delay * 2))
        else:
            LOG.info("inbox poll complete accepted=%s duplicates=%s",
                     result.get("accepted_count", 0), result.get("duplicate_count", 0))
            delay = interval
        stop.wait(delay)
