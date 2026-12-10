import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mac_orchestrator.registry import claim_session, transition_session, get_session
from mac_orchestrator.task import OrchestratorTaskError


class SessionRegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "private" / "sessions.sqlite3"
        self.task_id = "M6-2026-000123"
        self.digest = "a" * 64

    def register(self):
        return claim_session(self.db, task_id=self.task_id,
                             manifest_sha256=self.digest, backend="chatgpt_ui")

    def test_claim_and_exact_replay(self):
        self.assertTrue(self.register())
        self.assertFalse(self.register())

    def test_reject_api_backend(self):
        with self.assertRaisesRegex(OrchestratorTaskError, "API backend is disabled"):
            claim_session(self.db, task_id=self.task_id,
                          manifest_sha256=self.digest, backend="openai_api")

    def test_reject_task_id_reuse(self):
        self.register()
        with self.assertRaisesRegex(OrchestratorTaskError, "different session manifest"):
            claim_session(self.db, task_id=self.task_id,
                          manifest_sha256="b" * 64, backend="chatgpt_ui")

    def test_tracks_session_state_without_task_lifecycle_states(self):
        self.register()
        creating = transition_session(self.db, task_id=self.task_id, session_state="creating")
        self.assertEqual(creating["session_state"], "creating")
        created = transition_session(self.db, task_id=self.task_id, session_state="created",
                                     session_ref="conv_123")
        self.assertEqual(created["session_ref"], "conv_123")
        bound = transition_session(self.db, task_id=self.task_id, session_state="bound")
        self.assertEqual(bound["session_state"], "bound")
        self.assertNotIn("status", bound)
        self.assertNotIn("completed", bound)

    def test_unknown_requires_explicit_reconciliation(self):
        self.register()
        transition_session(self.db, task_id=self.task_id, session_state="creating")
        transition_session(self.db, task_id=self.task_id, session_state="unknown",
                           error_code="SEND_OUTCOME_AMBIGUOUS")
        with self.assertRaisesRegex(OrchestratorTaskError, "explicit reconciliation"):
            transition_session(self.db, task_id=self.task_id, session_state="created",
                               session_ref="conv_123")
        result = transition_session(self.db, task_id=self.task_id, session_state="created",
                                     session_ref="conv_123", reconciliation_confirmed=True)
        self.assertEqual(result["session_state"], "created")

    def test_session_reference_cannot_be_replaced(self):
        self.register()
        transition_session(self.db, task_id=self.task_id, session_state="creating")
        transition_session(self.db, task_id=self.task_id, session_state="created",
                           session_ref="conv_123")
        with self.assertRaisesRegex(OrchestratorTaskError, "cannot be replaced"):
            transition_session(self.db, task_id=self.task_id, session_state="bound",
                               session_ref="conv_456")

    def test_created_requires_session_reference(self):
        self.register()
        transition_session(self.db, task_id=self.task_id, session_state="creating")
        with self.assertRaisesRegex(OrchestratorTaskError, "requires a session reference"):
            transition_session(self.db, task_id=self.task_id, session_state="created")

    def test_reject_terminal_transition(self):
        self.register()
        transition_session(self.db, task_id=self.task_id, session_state="cancelled")
        with self.assertRaisesRegex(OrchestratorTaskError, "invalid session transition"):
            transition_session(self.db, task_id=self.task_id, session_state="creating")

    def test_read_session_record(self):
        self.register()
        row = get_session(self.db, self.task_id)
        self.assertEqual(row["session_state"], "registered")
        self.assertIsNone(row["session_ref"])

    def test_private_directory_required(self):
        public = Path(self.tmp.name) / "public"
        public.mkdir(mode=0o755)
        with self.assertRaisesRegex(OrchestratorTaskError, "must be private"):
            get_session(public / "sessions.sqlite3", self.task_id)

    def test_registry_closes_connection_on_initialization_failure(self):
        class TrackedConnection(sqlite3.Connection):
            closed = False
            def close(self):
                super().close()
                self.closed = True

        self.db.parent.mkdir(parents=True)
        self.db.parent.chmod(0o700)
        self.db.write_text("not sqlite")
        db = sqlite3.connect(self.db, factory=TrackedConnection)
        with patch("mac_orchestrator.registry.sqlite3.connect", return_value=db):
            with self.assertRaises(sqlite3.DatabaseError):
                get_session(self.db, self.task_id)
        self.assertTrue(db.closed)


if __name__ == "__main__":
    unittest.main()
