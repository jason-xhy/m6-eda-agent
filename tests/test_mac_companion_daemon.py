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
            from mac_companion.runner import (
                _claim_task, _mark_task_executed, _mark_task_published, _reserve_publication, _sha,
            )
            digest = hashlib.sha256(self.raw).hexdigest()
            _claim_task(ledger, self.task_id, digest)
            result_path = state / f"{self.task_id}.json"
            result_path.write_text('{"task_id":"A-DAEMON-001"}')
            _mark_task_executed(ledger, self.task_id, result_path, _sha(result_path.read_bytes()))
            self.assertTrue(_reserve_publication(ledger, self.task_id))
            _mark_task_published(ledger, self.task_id)
            result = poll_once(state, github_call=self.github)
            self.assertEqual(result["published"], [])
            self.assertEqual(result["discovered"], 1)

    def test_poll_recovers_saved_result_without_inbox_manifest(self):
        from mac_companion.cloud_probe import safe_result
        from mac_companion.runner import _claim_task, _mark_task_executed, _atomic_json, _sha, _ledger_states
        with TemporaryDirectory() as tmp:
            state = Path(tmp)
            ledger = state / "ledger.sqlite3"
            digest = hashlib.sha256(self.raw).hexdigest()
            _claim_task(ledger, self.task_id, digest)
            path = state / f"{self.task_id}.json"
            _atomic_json(path, safe_result(self.task_id, TASK_COMMIT, digest,
                                          {"status": "success", "exit_code": 0},
                                          "eda.invoke_help"))
            _mark_task_executed(ledger, self.task_id, path, _sha(path.read_bytes()))
            def missing_inbox(method, endpoint, body=None):
                if "/contents/inbox/a?ref=" in endpoint:
                    return []
                if "/inbox/" in endpoint or "/commits/" in endpoint:
                    raise AssertionError("must not refetch the executed task")
                return self.github(method, endpoint, body)
            with unittest.mock.patch("mac_companion.daemon.run_once") as run:
                result = poll_once(state, github_call=missing_inbox, max_tasks=1)
            run.assert_not_called()
            self.assertEqual(result["published"][0]["task_id"], self.task_id)
            self.assertEqual(_ledger_states(ledger)[self.task_id], "published")
            self.assertEqual(len(self.uploads), 1)

    def test_poll_recovers_saved_result_under_symlinked_state_directory(self):
        from mac_companion.cloud_probe import safe_result
        from mac_companion.runner import _claim_task, _mark_task_executed, _atomic_json, _sha, _ledger_states
        with TemporaryDirectory() as tmp:
            real_state = Path(tmp) / "real-state"
            real_state.mkdir()
            state = Path(tmp) / "state-link"
            state.symlink_to(real_state, target_is_directory=True)
            ledger = state / "ledger.sqlite3"
            digest = hashlib.sha256(self.raw).hexdigest()
            _claim_task(ledger, self.task_id, digest)
            path = state / f"{self.task_id}.json"
            _atomic_json(path, safe_result(self.task_id, TASK_COMMIT, digest,
                                          {"status": "success", "exit_code": 0},
                                          "eda.invoke_help"))
            _mark_task_executed(ledger, self.task_id, path, _sha(path.read_bytes()))
            def missing_inbox(method, endpoint, body=None):
                if "/contents/inbox/a?ref=" in endpoint:
                    return []
                if "/inbox/" in endpoint or "/commits/" in endpoint:
                    raise AssertionError("must not refetch the executed task")
                return self.github(method, endpoint, body)
            with unittest.mock.patch("mac_companion.daemon.run_once") as run:
                result = poll_once(state, github_call=missing_inbox, max_tasks=1)
            run.assert_not_called()
            self.assertEqual(result["published"][0]["task_id"], self.task_id)
            self.assertEqual(_ledger_states(ledger)[self.task_id], "published")
            self.assertEqual(len(self.uploads), 1)

    def test_poll_rejects_symlinked_result_file_and_outside_directory_result(self):
        from mac_companion.cloud_probe import _load_executed_result, safe_result
        from mac_companion.runner import _claim_task, _mark_task_executed, _atomic_json, _sha, _ledger_states
        with TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            outside = Path(tmp) / "outside"
            state.mkdir()
            outside.mkdir()
            digest = hashlib.sha256(self.raw).hexdigest()
            payload = safe_result(self.task_id, TASK_COMMIT, digest,
                                  {"status": "success", "exit_code": 0}, "eda.invoke_help")
            outside_file = outside / f"{self.task_id}.json"
            _atomic_json(outside_file, payload)
            outside_sha = _sha(outside_file.read_bytes())

            # Outside directory with matching filename must be rejected.
            with self.assertRaises(ProbeError):
                _load_executed_result(
                    state,
                    {"result_path": str(outside_file), "result_sha256": outside_sha},
                    self.task_id,
                    digest,
                )

            # Symlinked result file inside state directory must be rejected and not published.
            ledger = state / "ledger.sqlite3"
            _claim_task(ledger, self.task_id, digest)
            link_path = state / f"{self.task_id}.json"
            link_path.symlink_to(outside_file)
            _mark_task_executed(ledger, self.task_id, link_path, outside_sha)
            with self.assertRaises(ProbeError):
                _load_executed_result(
                    state,
                    {"result_path": str(link_path), "result_sha256": outside_sha},
                    self.task_id,
                    digest,
                )
            with unittest.mock.patch("mac_companion.daemon.run_once") as run:
                result = poll_once(state, github_call=lambda m, e, b=None: [] if "/contents/inbox/a?ref=" in e else self.github(m, e, b), max_tasks=1)
            run.assert_not_called()
            self.assertEqual(result["published"], [])
            self.assertEqual(_ledger_states(ledger)[self.task_id], "publish_ready")
            self.assertEqual(len(self.uploads), 0)


    def test_discovery_failure_reports_partial_without_attempting_new_execution(self):
        from mac_companion import daemon
        for error in (ProbeError("private failure"), OSError("private path")):
            with TemporaryDirectory() as tmp, \
                 unittest.mock.patch.object(daemon, "discover_pending", side_effect=error), \
                 unittest.mock.patch.object(daemon, "run_once") as run:
                result = poll_once(Path(tmp), github_call=self.github)
                self.assertEqual(result["status"], "partial")
                self.assertEqual(result["published"], [])
                self.assertEqual(result["discovery_error"], {"error_type": type(error).__name__})
                self.assertNotIn("private", json.dumps(result))
                run.assert_not_called()

    def test_programming_error_in_discovery_is_not_silenced(self):
        from mac_companion import daemon
        with TemporaryDirectory() as tmp, \
             unittest.mock.patch.object(daemon, "discover_pending", side_effect=AssertionError):
            with self.assertRaises(AssertionError):
                poll_once(Path(tmp), github_call=self.github)
