import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from mac_companion.supervisor import SupervisorError, get_task
from mac_orchestrator.supervisor_intake import import_cloud_task


class SupervisorIntakeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "private" / "supervisor.sqlite3"
        self.task = {
            "schema_version": "1",
            "task_id": "M6-2026-000123",
            "title": "Inspect public demo",
            "session_backend": "chatgpt_ui",
            "objective": "Read-only inspection of the public synthetic EDA demo.",
            "acceptance_criteria": ["Record metadata", "Return evidence"],
            "repository": "jason-xhy/m6-eda-agent",
            "branch": "eda/h001-readonly-integration",
            "allowed_tools": ["companion.health", "companion.eda.doc_api"],
            "mode": "read_only",
            "max_runtime_minutes": 30,
            "max_tool_calls": 100,
        }
        self.manifest = hashlib.sha256(b"trusted immutable manifest").hexdigest()
        self.commit = "a" * 40

    def test_imports_cloud_task_into_generic_supervisor(self):
        imported, created = import_cloud_task(
            self.db, task=self.task, manifest_sha256=self.manifest,
            source_commit_sha=self.commit,
        )
        self.assertTrue(created)
        self.assertEqual(imported["task_id"], self.task["task_id"])
        self.assertEqual(imported["project_id"], "m6-eda-agent")
        self.assertEqual(imported["status"], "ready")
        stored = get_task(self.db, self.task["task_id"], include_payload=True)
        self.assertEqual(stored["payload"]["manifest_sha256"], self.manifest)
        self.assertEqual(stored["payload"]["source_commit_sha"], self.commit)
        self.assertEqual(stored["required_capabilities"], self.task["allowed_tools"])

    def test_duplicate_import_is_idempotent(self):
        first, created = import_cloud_task(
            self.db, task=self.task, manifest_sha256=self.manifest,
            source_commit_sha=self.commit,
        )
        second, duplicate_created = import_cloud_task(
            self.db, task=self.task, manifest_sha256=self.manifest,
            source_commit_sha=self.commit,
        )
        self.assertTrue(created)
        self.assertFalse(duplicate_created)
        self.assertEqual(first["payload_sha256"], second["payload_sha256"])

    def test_task_id_reuse_with_changed_manifest_is_rejected(self):
        import_cloud_task(self.db, task=self.task, manifest_sha256=self.manifest,
                          source_commit_sha=self.commit)
        changed = dict(self.task, objective="different objective")
        with self.assertRaisesRegex(SupervisorError, "different cloud manifest"):
            import_cloud_task(self.db, task=changed, manifest_sha256="b" * 64,
                              source_commit_sha=self.commit)

    def test_rejects_non_chatgpt_or_write_task(self):
        with self.assertRaisesRegex(SupervisorError, "read-only ChatGPT"):
            import_cloud_task(self.db, task=dict(self.task, mode="write"),
                              manifest_sha256=self.manifest, source_commit_sha=self.commit)
        with self.assertRaisesRegex(SupervisorError, "read-only ChatGPT"):
            import_cloud_task(self.db, task=dict(self.task, session_backend="openai_api"),
                              manifest_sha256=self.manifest, source_commit_sha=self.commit)

    def test_rejects_invalid_commit_or_digest(self):
        with self.assertRaisesRegex(SupervisorError, "manifest digest"):
            import_cloud_task(self.db, task=self.task, manifest_sha256="bad",
                              source_commit_sha=self.commit)
        with self.assertRaisesRegex(SupervisorError, "source commit"):
            import_cloud_task(self.db, task=self.task, manifest_sha256=self.manifest,
                              source_commit_sha="bad")
