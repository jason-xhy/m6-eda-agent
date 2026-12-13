import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from mac_companion.delivery import claim_next, get_delivery
from mac_companion.supervisor import SupervisorError, create_task, get_task
from mac_orchestrator.chat_dispatch import build_chat_prompt, enqueue_ready_task


class ChatDispatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.supervisor_db = Path(self.tmp.name) / "supervisor" / "tasks.sqlite3"
        self.delivery_db = Path(self.tmp.name) / "delivery" / "messages.sqlite3"
        self.task = create_task(
            self.supervisor_db,
            task_id="M6-CHAT-001",
            project_id="m6-eda-agent",
            kind="engineering",
            title="Inspect public demo",
            objective="Read-only inspect the synthetic demo project.",
            acceptance_criteria=["Extract component references", "Report source version"],
            payload={
                "repository": "jason-xhy/m6-eda-agent",
                "branch": "eda/h001-readonly-integration",
                "session_backend": "chatgpt_ui",
                "allowed_tools": ["companion.health", "companion.eda.doc_api"],
                "mode": "read_only",
            },
            constraints={"no_project_writes": True},
            required_capabilities=["companion.health", "companion.eda.doc_api"],
        )
        self.task = get_task(self.supervisor_db, "M6-CHAT-001", include_payload=True)

    def test_build_prompt_contains_scope_and_no_api_policy(self):
        prompt = build_chat_prompt(self.task)
        self.assertIn("Task ID: M6-CHAT-001", prompt)
        self.assertIn("Mode: READ ONLY", prompt)
        self.assertIn("companion.eda.doc_api", prompt)
        self.assertIn("Do not use OpenAI API", prompt)
        self.assertIn("Do not self-approve", prompt)
        self.assertIn("black-box and white-box checks on every iteration", prompt)
        self.assertNotIn("shell_command", prompt)

    def test_enqueue_is_durable_and_idempotent(self):
        first = enqueue_ready_task(self.supervisor_db, self.delivery_db,
                                   task_id="M6-CHAT-001", now=100)
        second = enqueue_ready_task(self.supervisor_db, self.delivery_db,
                                    task_id="M6-CHAT-001", now=101)
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(first["message_id"], second["message_id"])
        self.assertFalse(first["api_call"])
        with closing(sqlite3.connect(self.delivery_db)) as db:
            self.assertEqual(db.execute("SELECT message_id, project_id FROM delivery_projects").fetchall(),
                             [(first["message_id"], "m6-eda-agent")])
        queued = claim_next(self.delivery_db, transport="chatgpt.ui", now=100)
        self.assertEqual(queued["payload"]["task_id"], "M6-CHAT-001")
        self.assertEqual(queued["payload"]["mode"], "Chat")
        self.assertFalse(queued["payload"]["api_call"])

    def test_only_ready_tasks_can_be_dispatched(self):
        create_task(
            self.supervisor_db, task_id="M6-WAIT-001", project_id="m6-eda-agent",
            kind="engineering", title="Wait", objective="Wait for prerequisite",
            acceptance_criteria=["done"], payload={
                "repository": "jason-xhy/m6-eda-agent",
                "branch": "eda/h001-readonly-integration",
                "session_backend": "chatgpt_ui",
                "allowed_tools": ["companion.health"], "mode": "read_only",
            }, depends_on=["M6-CHAT-001"],
        )
        with self.assertRaisesRegex(SupervisorError, "only ready"):
            enqueue_ready_task(self.supervisor_db, self.delivery_db, task_id="M6-WAIT-001")

    def test_approval_required_task_is_not_dispatched_before_approval(self):
        create_task(
            self.supervisor_db, task_id="M6-APPROVAL-001", project_id="m6-eda-agent",
            kind="engineering", title="Approval", objective="Approval gated",
            acceptance_criteria=["approved"], payload={
                "repository": "jason-xhy/m6-eda-agent",
                "branch": "eda/h001-readonly-integration",
                "session_backend": "chatgpt_ui",
                "allowed_tools": ["companion.health"], "mode": "read_only",
            }, requires_approval=True,
        )
        with self.assertRaisesRegex(SupervisorError, "only ready"):
            enqueue_ready_task(self.supervisor_db, self.delivery_db,
                               task_id="M6-APPROVAL-001")

    def test_rejects_non_chatgpt_or_write_capability_payload(self):
        task = dict(self.task)
        task["payload"] = dict(self.task["payload"], mode="write")
        with self.assertRaisesRegex(SupervisorError, "not authorized"):
            build_chat_prompt(task)
