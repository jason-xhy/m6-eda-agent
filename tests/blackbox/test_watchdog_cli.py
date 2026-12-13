"""Black-box contract tests: invoke the real CLI in separate processes.

Fixtures use the documented state-store APIs. Assertions use exit codes, JSON
output and subsequent observable behavior; no SQL, private helpers or mocks.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from mac_companion.delivery import enqueue, claim_next as claim_message
from mac_companion.supervisor import create_task, claim_next, record_worker_heartbeat

ROOT = Path(__file__).resolve().parents[2]


class WatchdogCLIContractTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tasks = self.root / "tasks.db"
        self.messages = self.root / "messages.db"
        self.status = self.root / "status.json"
        self.env = dict(os.environ, HOME=str(self.root), PYTHONPATH=str(ROOT))
        self.args = ["--supervisor-db", str(self.tasks),
                     "--delivery-db", str(self.messages),
                     "--status-file", str(self.status)]

    def cli(self, *extra):
        return subprocess.run(
            [sys.executable, "-m", "mac_companion.watchdog", *self.args, *extra],
            cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=15,
        )

    def seed(self):
        now = time.time() - 120
        create_task(self.tasks, task_id="FIXTURE-TASK", project_id="demo",
                    kind="research", title="fixture-private-title",
                    objective="fixture-private-objective",
                    acceptance_criteria=["verify"], now=now)
        claim_next(self.tasks, builder_id="fixture-builder", workspace_id="fixture-workspace",
                   now=now, lease_seconds=30)
        enqueue(self.messages, message_id="FIXTURE-MSG", transport="chatgpt.ui",
                payload={"prompt": "fixture-private-prompt"}, now=now)
        claim_message(self.messages, transport="chatgpt.ui", now=now, lease_seconds=30)
        record_worker_heartbeat(self.tasks, worker="daemon-a", phase="polling", now=now)

    def test_empty_state_has_no_false_activity(self):
        p = self.cli("--once")
        self.assertEqual(p.returncode, 0, p.stderr)
        state = json.loads(p.stdout)
        self.assertEqual(state["schema_version"], "1")
        self.assertEqual(sum(state["task_counts"].values()), 0)
        self.assertEqual(sum(state["message_counts"].values()), 0)
        self.assertEqual(state["workers"]["daemon-a"]["freshness"], "unknown")
        self.assertFalse(state["automatic_replay"])
        self.assertEqual(json.loads(self.status.read_text()), state)

    def test_restart_observes_timeout_once_without_replaying(self):
        self.seed()
        first = self.cli("--once", "--heartbeat-timeout", "30")
        self.assertEqual(first.returncode, 0, first.stderr)
        state = json.loads(first.stdout)
        self.assertEqual(state["task_counts"]["interrupted"], 1)
        self.assertEqual(state["message_counts"]["unknown"], 1)
        self.assertEqual(state["newly_interrupted_tasks"], 1)
        self.assertEqual(state["newly_unknown_messages"], 1)
        self.assertEqual(state["workers"]["daemon-a"]["freshness"], "stale")
        # A new process observes durable state, not another execution.
        second = self.cli("--once")
        self.assertEqual(second.returncode, 0, second.stderr)
        again = json.loads(second.stdout)
        self.assertEqual(again["task_counts"]["interrupted"], 1)
        self.assertEqual(again["message_counts"]["unknown"], 1)
        self.assertEqual(again["newly_interrupted_tasks"], 0)
        self.assertEqual(again["newly_unknown_messages"], 0)

    def test_invalid_configuration_fails_before_state_change(self):
        self.seed()
        p = self.cli("--once", "--progress-timeout", "1")
        self.assertEqual(p.returncode, 2)
        self.assertEqual(json.loads(p.stdout)["status"], "blocked")
        self.assertFalse(self.status.exists())
        recovered = self.cli("--once")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertEqual(json.loads(recovered.stdout)["newly_interrupted_tasks"], 1)

    def test_snapshot_and_cli_output_do_not_expose_fixture_contents(self):
        self.seed()
        p = self.cli("--once")
        self.assertEqual(p.returncode, 0, p.stderr)
        combined = p.stdout + p.stderr + self.status.read_text()
        for marker in ("fixture-private", "FIXTURE-TASK", "FIXTURE-MSG",
                       "fixture-builder", "fixture-workspace"):
            self.assertNotIn(marker, combined)

    def test_invalid_cloud_snapshot_rejected_without_network(self):
        self.status.write_text('{"private_prompt":"not allowed"}')
        p = subprocess.run(
            [sys.executable, "-m", "mac_companion.status_sync",
             "--status-file", str(self.status)], cwd=ROOT, env=self.env,
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(p.returncode, 2)
        self.assertEqual(json.loads(p.stdout)["status"], "blocked")
        self.assertNotIn("private_prompt", p.stdout + p.stderr)


if __name__ == "__main__":
    unittest.main()
