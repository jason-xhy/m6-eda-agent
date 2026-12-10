"""One-shot D004 inbox poll. It validates and records tasks; it creates no AI sessions."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path

from mac_orchestrator.github_inbox import GitHubContentsInbox, GitHubInboxConfig, InboxError
from mac_orchestrator.supervisor_intake import import_cloud_task
from mac_companion.supervisor import record_worker_heartbeat


def main() -> int:
    control_repository = os.environ.get("M6_CONTROL_REPOSITORY", "").strip()
    if not control_repository:
        print("M6_CONTROL_REPOSITORY is required; use a dedicated private control repository.", file=sys.stderr)
        return 2

    db_path = None
    try:
        config = GitHubInboxConfig(
            control_repository=control_repository,
            trusted_actor=os.environ.get("M6_GITHUB_ACTOR", "jason-xhy"),
            control_branch=os.environ.get("M6_CONTROL_BRANCH", "main"),
            task_repository=os.environ.get("M6_TASK_REPOSITORY", "jason-xhy/m6-eda-agent"),
        )
        db_path = Path(os.environ.get(
            "M6_SUPERVISOR_DB",
            "~/Library/Application Support/M6 EDA Agent/supervisor.sqlite3",
        )).expanduser()

        record_worker_heartbeat(db_path, worker="daemon-b", phase="polling")
        pending = GitHubContentsInbox(config).fetch_pending()
        accepted = []
        duplicates = []
        for item in pending:
            supervisor_task, created = import_cloud_task(
                db_path,
                task=item.task,
                manifest_sha256=item.manifest_sha256,
                source_commit_sha=item.source_commit_sha,
            )
            summary = {
                "task_id": item.task["task_id"],
                "backend": item.task["session_backend"],
                "manifest_sha256": item.manifest_sha256,
                "source_commit_sha": item.source_commit_sha,
                "supervisor_status": supervisor_task["status"],
            }
            (accepted if created else duplicates).append(summary)
        record_worker_heartbeat(db_path, worker="daemon-b", phase="intake_complete")
    except (InboxError, OSError, ValueError, sqlite3.Error) as exc:
        if db_path is not None:
            try:
                record_worker_heartbeat(db_path, worker="daemon-b", phase="degraded")
            except (OSError, ValueError, sqlite3.Error):
                pass
        print(json.dumps({"status": "error", "error_type": type(exc).__name__}, ensure_ascii=False))
        return 2

    print(json.dumps({
        "status": "ok",
        "accepted_count": len(accepted),
        "duplicate_count": len(duplicates),
        "accepted": accepted,
        "duplicates": duplicates,
        "sessions_created": 0,
    }, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
