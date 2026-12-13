"""Public A transport contract with a synthetic GitHub service and no EDA."""
import base64
import hashlib
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from mac_companion.cloud_probe import REPO, ProbeError, run_once
from mac_companion.daemon import poll_once

TASK = "A-BLACKBOX-RECOVERY"
COMMIT = "b" * 40
PARENT = "a" * 40


class OutboxRecoveryContract(unittest.TestCase):
    def test_published_recovery_remains_observable_when_inbox_is_unavailable(self):
        raw = json.dumps({
            "schema_version": "1", "task_id": TASK, "operation": "eda.invoke_help",
            "parameters": {}, "requested_by_commit": PARENT, "mode": "read_only",
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        }).encode()
        actor = {"login": "jason-xhy"}
        outbox = {}
        executions = []
        uploads = []
        reject_upload = True
        fail_inbox = True

        def github(method, endpoint, body=None):
            if endpoint == "user":
                return actor
            if endpoint == f"repos/{REPO}":
                return {"private": True, "full_name": REPO}
            if endpoint == f"repos/{REPO}/contents/inbox/a/{TASK}.json?ref={COMMIT}":
                return {"type": "file", "path": f"inbox/a/{TASK}.json",
                        "encoding": "base64", "size": len(raw),
                        "content": base64.b64encode(raw).decode()}
            if endpoint == f"repos/{REPO}/commits/{COMMIT}":
                return {"sha": COMMIT, "author": actor, "committer": actor,
                        "parents": [{"sha": PARENT}]}
            if endpoint == f"repos/{REPO}/contents/outbox/a/{TASK}.json" and method == "PUT":
                uploads.append(body["content"])
                if reject_upload:
                    raise ProbeError("synthetic failed publication")
                outbox["content"] = body["content"]
                return {"commit": {"sha": "c" * 40}}
            if endpoint == f"repos/{REPO}/contents/outbox/a/{TASK}.json?ref=main":
                if not outbox:
                    raise ProbeError("synthetic missing result")
                return outbox
            if endpoint == f"repos/{REPO}/contents/inbox/a?ref=main":
                if fail_inbox:
                    raise ProbeError("synthetic inbox outage; private details")
                return []
            raise AssertionError("unexpected operation")

        def eda(operation, parameters):
            executions.append(operation)
            return {"status": "success", "exit_code": 0}

        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp)
            with self.assertRaises(ProbeError):
                run_once(TASK, COMMIT, hashlib.sha256(raw).hexdigest(), state,
                         github_call=github, run=eda)
            reject_upload = False
            result = poll_once(state, github_call=github, max_tasks=2)
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["published"], [{
                "task_id": TASK, "operation": "eda.invoke_help",
                "execution_status": "success",
            }])
            self.assertEqual(result["discovery_error"], {"error_type": "ProbeError"})
            self.assertNotIn("private details", json.dumps(result))
            self.assertEqual(executions, ["eda.invoke_help"])
            self.assertEqual(len(uploads), 2)
            self.assertEqual(uploads[0], uploads[1])
            self.assertEqual(json.loads(base64.b64decode(outbox["content"]))["task_id"], TASK)
            fail_inbox = False
            next_result = poll_once(state, github_call=github, max_tasks=2)
            self.assertEqual(next_result["status"], "ok")
            self.assertEqual(next_result["published"], [])
            self.assertNotIn("discovery_error", next_result)
            self.assertEqual(len(uploads), 2)
            self.assertEqual(executions, ["eda.invoke_help"])
