import base64
import hashlib
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from mac_companion.daemon import discover_pending, poll_once, _task_commits
from mac_companion.cloud_probe import REPO, ProbeError

PARENT = "a" * 40
TASK_COMMIT = "b" * 40
BLOB = "c" * 40


def manifest(task_id="A-DAEMON-001"):
    return json.dumps({
        "schema_version": "1", "task_id": task_id,
        "operation": "eda.invoke_help", "parameters": {},
        "requested_by_commit": PARENT, "mode": "read_only",
        "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
    }).encode()


class DaemonTests(unittest.TestCase):
    def setUp(self):
        self.raw = manifest()
        self.task_id = "A-DAEMON-001"
        self.uploads = []

    def github(self, method, endpoint, body=None):
        if endpoint == "user":
            return {"login": "jason-xhy"}
        if endpoint == f"repos/{REPO}":
            return {"private": True, "full_name": REPO}
        if endpoint == f"repos/{REPO}/contents/inbox/a?ref=main":
            return [{"type": "file", "name": f"{self.task_id}.json",
                     "path": f"inbox/a/{self.task_id}.json", "sha": BLOB}]
        if endpoint == f"repos/{REPO}/commits?path=inbox/a/{self.task_id}.json&per_page=1&sha=main":
            return [{"sha": TASK_COMMIT, "author": {"login": "jason-xhy"},
                     "committer": {"login": "jason-xhy"}}]
        if endpoint == f"repos/{REPO}/contents/inbox/a/{self.task_id}.json?ref={TASK_COMMIT}":
            return {"type": "file", "path": f"inbox/a/{self.task_id}.json",
                    "encoding": "base64", "size": len(self.raw),
                    "content": base64.b64encode(self.raw).decode()}
        if endpoint == f"repos/{REPO}/commits/{TASK_COMMIT}":
            return {"sha": TASK_COMMIT, "author": {"login": "jason-xhy"},
                    "committer": {"login": "jason-xhy"},
                    "parents": [{"sha": PARENT}]}
        if method == "PUT":
            self.uploads.append((endpoint, body))
            return {"commit": {"sha": "d" * 40}}
        raise AssertionError(endpoint)

    def test_discover_pins_only_trusted_private_task(self):
        pins = discover_pending(self.github)
        self.assertEqual(pins, [{
            "task_id": self.task_id, "commit": TASK_COMMIT,
            "sha256": hashlib.sha256(self.raw).hexdigest(),
        }])

    def test_reject_untrusted_commit_author(self):
        def bad(method, endpoint, body=None):
            value = self.github(method, endpoint, body)
            if "/commits?path=" in endpoint:
                value[0]["author"]["login"] = "untrusted"
            return value
        with self.assertRaisesRegex(ProbeError, "trusted actor"):
            discover_pending(bad)

    def test_reject_untrusted_committer(self):
        def bad(method, endpoint, body=None):
            value = self.github(method, endpoint, body)
            if "/commits?path=" in endpoint:
                value[0]["committer"]["login"] = "untrusted"
            return value
        with self.assertRaisesRegex(ProbeError, "trusted actor"):
            discover_pending(bad)

    def test_poll_once_executes_and_publishes(self):
        with TemporaryDirectory() as tmp:
            run = Mock(return_value={
                "operation": "eda.invoke_help", "execution_status": "success",
            })
            from mac_companion import daemon
            with unittest.mock.patch.object(daemon, "run_once", run):
                result = poll_once(Path(tmp), github_call=self.github)
            self.assertEqual(result["status"], "ok")
            self.assertEqual(result["published"][0]["task_id"], self.task_id)
            run.assert_called_once()

    def test_reject_max_task_overflow(self):
        with self.assertRaises(ValueError):
            discover_pending(self.github, max_tasks=0)

    def test_discover_skips_locally_processed_task_ids(self):
        pins = discover_pending(self.github, skip_task_ids={self.task_id})
        self.assertEqual(pins, [])

    def test_poll_once_does_not_requery_published_tasks(self):
        with TemporaryDirectory() as tmp:
            state = Path(tmp)
            ledger = state / "ledger.sqlite3"
            from mac_companion.runner import _claim_task, _mark_task_executed, _mark_task_published, _sha
            digest = hashlib.sha256(self.raw).hexdigest()
            _claim_task(ledger, self.task_id, digest)
            result_path = state / f"{self.task_id}.json"
            result_path.write_text('{"task_id":"A-DAEMON-001"}')
            _mark_task_executed(ledger, self.task_id, result_path, _sha(result_path.read_bytes()))
            _mark_task_published(ledger, self.task_id)
            result = poll_once(state, github_call=self.github)
            self.assertEqual(result["published"], [])
            self.assertEqual(result["discovered"], 1)
