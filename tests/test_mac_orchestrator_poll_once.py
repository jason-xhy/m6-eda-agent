import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from mac_companion.supervisor import get_task, runtime_summary
from mac_orchestrator.github_inbox import PendingTask
from mac_orchestrator.poll_once import main, run_once


def cloud_task(objective="Inspect public synthetic EDA demo"):
    now = datetime.now(timezone.utc)
    return {
        "schema_version": "1",
        "task_id": "M6-2026-000123",
        "title": "Inspect public demo",
        "session_backend": "chatgpt_ui",
        "objective": objective,
        "acceptance_criteria": ["Record project metadata"],
        "repository": "jason-xhy/m6-eda-agent",
        "branch": "eda/h001-readonly-integration",
        "allowed_tools": ["companion.health"],
        "mode": "read_only",
        "max_runtime_minutes": 30,
        "max_tool_calls": 100,
        "created_at": (now - timedelta(minutes=1)).isoformat(),
        "expires_at": (now + timedelta(hours=1)).isoformat(),
        "requested_by_commit": "a" * 40,
    }


class PollOnceSupervisorIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "private" / "supervisor.sqlite3"
        self.item = PendingTask(
            task=cloud_task(),
            manifest_sha256="b" * 64,
            source_commit_sha="c" * 40,
            blob_sha="d" * 40,
            path="inbox/M6-2026-000123.json",
        )
        self.env = {
            "M6_CONTROL_REPOSITORY": "jason-xhy/m6-eda-agent-control",
            "M6_SUPERVISOR_DB": str(self.db),
        }

    def run_main(self):
        output = io.StringIO()
        with patch.dict(os.environ, self.env, clear=True), \
             patch("mac_orchestrator.github_inbox.shutil.which", return_value="/fixture/bin/gh"), \
             patch("mac_orchestrator.poll_once.GitHubContentsInbox.fetch_pending",
                   return_value=[self.item]), \
             contextlib.redirect_stdout(output):
            code = main()
        return code, json.loads(output.getvalue())

    def test_inbox_poll_imports_task_into_f003_supervisor(self):
        code, result = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(result["schema_version"], "1")
        self.assertEqual(result["accepted_count"], 1)
        self.assertEqual(result["sessions_created"], 0)
        task = get_task(self.db, self.item.task["task_id"], include_payload=True)
        self.assertEqual(task["status"], "ready")
        self.assertEqual(task["payload"]["manifest_sha256"], "b" * 64)
        self.assertEqual(runtime_summary(self.db)["workers"]["daemon-b"]["phase"], "intake_complete")

    def test_duplicate_inbox_poll_is_idempotent(self):
        first_code, first = self.run_main()
        second_code, second = self.run_main()
        self.assertEqual((first_code, second_code), (0, 0))
        self.assertEqual(first["accepted_count"], 1)
        self.assertEqual(second["duplicate_count"], 1)

    def test_changed_manifest_under_same_task_id_is_rejected(self):
        self.run_main()
        self.item = PendingTask(
            task=cloud_task("changed objective"),
            manifest_sha256="e" * 64,
            source_commit_sha="f" * 40,
            blob_sha="1" * 40,
            path="inbox/M6-2026-000123.json",
        )
        code, result = self.run_main()
        self.assertEqual(code, 2)
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["schema_version"], "1")
        self.assertEqual(runtime_summary(self.db)["workers"]["daemon-b"]["phase"], "degraded")
