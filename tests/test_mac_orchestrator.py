import json
import unittest
from datetime import datetime, timedelta, timezone

from mac_orchestrator.task import parse_cloud_task, OrchestratorTaskError


def manifest(**overrides):
    now = datetime.now(timezone.utc)
    data = {
        "schema_version": "1",
        "task_id": "M6-2026-000123",
        "title": "Inspect public demo",
        "session_backend": "chatgpt_ui",
        "objective": "Read-only inspection of the public synthetic EDA demo.",
        "acceptance_criteria": ["Record project metadata", "Return evidence and limitations"],
        "repository": "jason-xhy/m6-eda-agent",
        "branch": "eda/h001-readonly-integration",
        "allowed_tools": ["companion.health", "companion.eda.doc_api"],
        "mode": "read_only",
        "max_runtime_minutes": 30,
        "max_tool_calls": 100,
        "created_at": (now - timedelta(minutes=1)).isoformat(),
        "expires_at": (now + timedelta(hours=1)).isoformat(),
        "requested_by_commit": "a" * 40,
    }
    data.update(overrides)
    return json.dumps(data).encode()


class OrchestratorTaskTests(unittest.TestCase):
    def test_accepts_valid_chatgpt_ui_task(self):
        task, digest = parse_cloud_task(manifest())
        self.assertEqual(task["session_backend"], "chatgpt_ui")
        self.assertEqual(len(digest), 64)

    def test_rejects_api_backend_to_preserve_token_free_ui_policy(self):
        with self.assertRaisesRegex(OrchestratorTaskError, "API backend is disabled"):
            parse_cloud_task(manifest(session_backend="openai_api"))

    def test_rejects_unknown_backend(self):
        with self.assertRaises(OrchestratorTaskError):
            parse_cloud_task(manifest(session_backend="browserless_shell"))

    def test_rejects_non_string_backend(self):
        with self.assertRaises(OrchestratorTaskError):
            parse_cloud_task(manifest(session_backend=[]))

    def test_rejects_untrusted_repository(self):
        with self.assertRaisesRegex(OrchestratorTaskError, "repository"):
            parse_cloud_task(manifest(repository="attacker/other-repo"))

    def test_rejects_untrusted_branch(self):
        with self.assertRaisesRegex(OrchestratorTaskError, "branch"):
            parse_cloud_task(manifest(branch="../../main"))

    def test_rejects_tool_escalation(self):
        with self.assertRaisesRegex(OrchestratorTaskError, "allowlist"):
            parse_cloud_task(manifest(allowed_tools=["companion.shell.exec"]))

    def test_rejects_write_mode(self):
        with self.assertRaisesRegex(OrchestratorTaskError, "read_only"):
            parse_cloud_task(manifest(mode="write"))

    def test_rejects_excessive_runtime(self):
        with self.assertRaises(OrchestratorTaskError):
            parse_cloud_task(manifest(max_runtime_minutes=999))

    def test_rejects_expired_task(self):
        expired = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        with self.assertRaisesRegex(OrchestratorTaskError, "currently valid"):
            parse_cloud_task(manifest(expires_at=expired))

    def test_rejects_duplicate_json_keys(self):
        raw = manifest().decode().replace('"mode": "read_only",', '"mode": "read_only", "mode": "write",')
        with self.assertRaisesRegex(OrchestratorTaskError, "duplicate"):
            parse_cloud_task(raw.encode())
