import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mac_orchestrator.registry import claim_task, transition_task, get_task
from mac_orchestrator.task import OrchestratorTaskError


class OrchestratorRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "state" / "orchestrator.sqlite"
        self.task_id = "M6-2026-000123"
        self.digest = "a" * 64

    def tearDown(self):
        self.tmp.cleanup()

    def test_claim_and_replay(self):
        self.assertTrue(claim_task(self.db, task_id=self.task_id,
                                   manifest_sha256=self.digest, backend="chatgpt_ui"))
        self.assertFalse(claim_task(self.db, task_id=self.task_id,
                                    manifest_sha256=self.digest, backend="chatgpt_ui"))

    def test_reject_api_backend(self):
        with self.assertRaisesRegex(OrchestratorTaskError, "API backend is disabled"):
            claim_task(self.db, task_id=self.task_id, manifest_sha256=self.digest, backend="openai_api")

    def test_reject_non_string_backend(self):
        with self.assertRaises(OrchestratorTaskError):
            claim_task(self.db, task_id=self.task_id, manifest_sha256=self.digest, backend=[])

    def test_reject_task_id_reuse(self):
        claim_task(self.db, task_id=self.task_id, manifest_sha256=self.digest, backend="chatgpt_ui")
        with self.assertRaisesRegex(OrchestratorTaskError, "reused"):
            claim_task(self.db, task_id=self.task_id, manifest_sha256="b" * 64, backend="chatgpt_ui")

    def test_state_transitions_and_session_binding(self):
        claim_task(self.db, task_id=self.task_id, manifest_sha256=self.digest, backend="chatgpt_ui")
        transition_task(self.db, task_id=self.task_id, status="creating_session")
        result = transition_task(self.db, task_id=self.task_id, status="session_running",
                                 session_ref="conv_123")
        self.assertEqual(result["session_ref"], "conv_123")
        result = transition_task(self.db, task_id=self.task_id, status="completed")
        self.assertEqual(result["status"], "completed")

    def test_reject_terminal_transition(self):
        claim_task(self.db, task_id=self.task_id, manifest_sha256=self.digest, backend="chatgpt_ui")
        transition_task(self.db, task_id=self.task_id, status="rejected")
        with self.assertRaisesRegex(OrchestratorTaskError, "invalid task transition"):
            transition_task(self.db, task_id=self.task_id, status="creating_session")

    def test_reject_session_replacement(self):
        claim_task(self.db, task_id=self.task_id, manifest_sha256=self.digest, backend="chatgpt_ui")
        transition_task(self.db, task_id=self.task_id, status="creating_session")
        transition_task(self.db, task_id=self.task_id, status="session_running", session_ref="conv_123")
        with self.assertRaisesRegex(OrchestratorTaskError, "cannot be replaced"):
            transition_task(self.db, task_id=self.task_id, status="failed", session_ref="conv_456")

    def test_read_record(self):
        claim_task(self.db, task_id=self.task_id, manifest_sha256=self.digest, backend="chatgpt_ui")
        row = get_task(self.db, self.task_id)
        self.assertEqual(row["status"], "accepted")
        self.assertIsNone(row["session_ref"])

    def test_registry_closes_connection_on_initialization_failure(self):
        class TrackedConnection(sqlite3.Connection):
            closed = False

            def close(self):
                super().close()
                self.closed = True

        self.db.parent.mkdir(parents=True)
        self.db.write_text("not sqlite")
        db = sqlite3.connect(self.db, factory=TrackedConnection)
        with patch("mac_orchestrator.registry.sqlite3.connect", return_value=db):
            with self.assertRaises(sqlite3.DatabaseError):
                get_task(self.db, self.task_id)
        self.assertTrue(db.closed)
