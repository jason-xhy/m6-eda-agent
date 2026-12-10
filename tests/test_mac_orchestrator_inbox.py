import base64
import unittest
from unittest.mock import patch

from mac_orchestrator.github_inbox import (
    GitHubContentsInbox, GitHubInboxConfig, InboxError,
)


PARENT = "a" * 40
SOURCE = "b" * 40
BLOB = "c" * 40


def task_bytes():
    import json
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    task = {
        "schema_version": "1",
        "task_id": "M6-2026-000123",
        "title": "Inspect public demo",
        "session_backend": "chatgpt_ui",
        "objective": "Read-only inspection of the public synthetic EDA demo.",
        "acceptance_criteria": ["Record metadata"],
        "repository": "jason-xhy/m6-eda-agent",
        "branch": "eda/h001-readonly-integration",
        "allowed_tools": ["companion.health"],
        "mode": "read_only",
        "max_runtime_minutes": 30,
        "max_tool_calls": 100,
        "created_at": (now - timedelta(minutes=1)).isoformat(),
        "expires_at": (now + timedelta(hours=1)).isoformat(),
        "requested_by_commit": PARENT,
    }
    return json.dumps(task).encode()


class GitHubInboxTests(unittest.TestCase):
    def make_inbox(self):
        return GitHubContentsInbox(
            GitHubInboxConfig(control_repository="jason-xhy/m6-eda-agent-control"),
            gh_path="/usr/bin/gh",
        )

    def responses(self, *, private=True, actor="jason-xhy", parent=PARENT):
        raw = task_bytes()
        encoded = base64.b64encode(raw).decode()
        return {
            "user": {"login": "jason-xhy"},
            "repos/jason-xhy/m6-eda-agent-control": {
                "private": private, "full_name": "jason-xhy/m6-eda-agent-control"
            },
            "repos/jason-xhy/m6-eda-agent-control/branches/main": {
                "commit": {"sha": PARENT}
            },
            "repos/jason-xhy/m6-eda-agent-control/contents/inbox?ref=main": [
                {"type": "file", "name": "M6-2026-000123.json",
                 "path": "inbox/M6-2026-000123.json", "sha": BLOB}
            ],
            "repos/jason-xhy/m6-eda-agent-control/contents/inbox/M6-2026-000123.json?ref=main": {
                "type": "file", "path": "inbox/M6-2026-000123.json",
                "sha": BLOB, "encoding": "base64", "content": encoded
            },
            "repos/jason-xhy/m6-eda-agent-control/commits?path=inbox/M6-2026-000123.json&per_page=1&sha=main": [
                {
                    "sha": SOURCE,
                    "author": {"login": actor},
                    "committer": {"login": actor},
                    "commit": {},
                    "parents": [{"sha": parent}]
                }
            ],
        }

    def test_accepts_task_from_private_repo_and_trusted_actor(self):
        inbox = self.make_inbox()
        data = self.responses()
        with patch.object(inbox, "_api_get", side_effect=lambda endpoint: data[endpoint]):
            tasks = inbox.fetch_pending()
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0].task["task_id"], "M6-2026-000123")
        self.assertEqual(tasks[0].source_commit_sha, SOURCE)
        import hashlib
        original = base64.b64decode(data["repos/jason-xhy/m6-eda-agent-control/contents/inbox/M6-2026-000123.json?ref=main"]["content"])
        self.assertEqual(tasks[0].raw_manifest, original)
        self.assertEqual(tasks[0].manifest_sha256, hashlib.sha256(original).hexdigest())
        self.assertNotIn("raw_manifest=", repr(tasks[0]))

    def test_rejects_public_control_repository(self):
        inbox = self.make_inbox()
        data = self.responses(private=False)
        with patch.object(inbox, "_api_get", side_effect=lambda endpoint: data[endpoint]):
            with self.assertRaisesRegex(InboxError, "must be private"):
                inbox.fetch_pending()

    def test_rejects_untrusted_commit_author(self):
        inbox = self.make_inbox()
        data = self.responses(actor="someone-else")
        with patch.object(inbox, "_api_get", side_effect=lambda endpoint: data[endpoint]):
            with self.assertRaisesRegex(InboxError, "trusted actor"):
                inbox.fetch_pending()

    def test_rejects_parent_commit_mismatch(self):
        inbox = self.make_inbox()
        data = self.responses(parent="d" * 40)
        with patch.object(inbox, "_api_get", side_effect=lambda endpoint: data[endpoint]):
            with self.assertRaisesRegex(InboxError, "parent commit"):
                inbox.fetch_pending()

    def test_rejects_task_filename_mismatch(self):
        inbox = self.make_inbox()
        data = self.responses()
        listing = data["repos/jason-xhy/m6-eda-agent-control/contents/inbox?ref=main"]
        listing[0]["name"] = "OTHER-123.json"
        listing[0]["path"] = "inbox/OTHER-123.json"
        data["repos/jason-xhy/m6-eda-agent-control/contents/inbox/OTHER-123.json?ref=main"] = {
            "type": "file", "path": "inbox/OTHER-123.json",
            "sha": BLOB, "encoding": "base64",
            "content": base64.b64encode(task_bytes()).decode()
        }
        data["repos/jason-xhy/m6-eda-agent-control/commits?path=inbox/OTHER-123.json&per_page=1&sha=main"] = [
            {"sha": SOURCE, "author": {"login": "jason-xhy"},
             "committer": {"login": "jason-xhy"}, "parents": [{"sha": PARENT}]}
        ]
        with patch.object(inbox, "_api_get", side_effect=lambda endpoint: data[endpoint]):
            with self.assertRaisesRegex(InboxError, "filename"):
                inbox.fetch_pending()

    def test_rejects_non_private_or_mismatched_identity_before_listing(self):
        inbox = self.make_inbox()
        data = self.responses()
        data["repos/jason-xhy/m6-eda-agent-control"]["full_name"] = "attacker/other"
        with patch.object(inbox, "_api_get", side_effect=lambda endpoint: data[endpoint]):
            with self.assertRaisesRegex(InboxError, "identity mismatch"):
                inbox.fetch_pending()
