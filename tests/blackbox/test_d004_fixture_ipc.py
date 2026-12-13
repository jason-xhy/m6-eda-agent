"""Observe D004 v1 from a child holding only its inherited channel."""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from mac_companion.d004_fixture_executor import serve_fixture_execution
from mac_companion.d004_fixture_ipc import request_execution
from mac_companion.d004_owner import D004AttemptOwner
from mac_orchestrator.receipt_scope import digest
from tests.d004_execution_fixture import ARGS, active_task
from tests.d004_ipc_child import NAMES, TOOL


HEALTH = "companion.health"


class FixtureIPCContractTests(unittest.TestCase):
    def exchange(self, owner, scope, root, command):
        server, child = socket.socketpair()
        with server, child, ThreadPoolExecutor() as pool:
            fd = child.fileno()
            with subprocess.Popen(
                [*command, sys.executable, "-m", "tests.d004_ipc_child",
                 str(fd), str(root)],
                pass_fds=(fd,), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            ) as process:
                child.close()
                worker = pool.submit(serve_fixture_execution, server, owner, scope)
                try:
                    output, stderr = process.communicate(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
                    raise
                self.assertEqual(process.returncode, 0, stderr)
                worker.result(timeout=10)
                return json.loads(output)

    @unittest.skipUnless(sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file(),
                         "macOS synthetic sandbox-exec fixture required")
    def test_subprocess_database_denial_keeps_real_fixture_channel_usable(self):
        with TemporaryDirectory(dir="/private/tmp") as temp:
            root = Path(temp).resolve()
            database = root / NAMES[0]
            binding, scope = active_task(database, limit=2)
            owner = D004AttemptOwner(database, binding["task_id"], binding["attempt"],
                                     clock=lambda: 1000)
            with closing(sqlite3.connect(database)) as anchor:
                anchor.execute("SELECT task_id FROM tasks").fetchone()
                self.assertTrue(all((root / name).is_file() for name in NAMES))
                control = self.exchange(owner, scope, root, [])
                (root / "child-probe").unlink()
                profile = ("(version 1) (allow default) "
                           f"(deny file-read* file-write* (subpath {json.dumps(str(root))}))")
                constrained = self.exchange(owner, scope, root,
                                            ["/usr/bin/sandbox-exec", "-p", profile])
                for observation in control, constrained:
                    result = observation["result"]
                    self.assertEqual(result["source"], "d004-offline-fixture")
                    self.assertEqual(result["stdout_redacted"], "Synthetic documentation for Fixture")
                    self.assertEqual(observation["uid"], os.getuid())
                for name in NAMES:
                    self.assertEqual(control[name], ["allowed", "allowed"])
                    self.assertEqual(constrained[name], ["denied", "denied"])
                self.assertEqual(control["create"], "allowed")
                self.assertEqual(constrained["create"], "denied")
                self.assertFalse((root / "child-probe").exists())
                owner.seal(scope)
                outcomes = []
                for observation in control, constrained:
                    result = observation["result"].copy()
                    receipt = result.pop("d004_receipt")
                    outcomes.append((receipt, digest(result)))
                self.assertCountEqual(owner.snapshot(scope), outcomes)
                self.assertNotEqual(outcomes[0][0], outcomes[1][0])
                for label, observation in (("control", control), ("constrained", constrained)):
                    print("D004 kernel fixture", label, json.dumps(observation, sort_keys=True),
                          flush=True)

    def test_health_result_uses_owner_executor_and_sealed_digest(self):
        with TemporaryDirectory() as temp:
            database = Path(temp) / NAMES[0]
            binding, scope = active_task(database, tools=(HEALTH,), limit=1)
            owner = D004AttemptOwner(database, binding["task_id"], binding["attempt"],
                                     clock=lambda: 1000)
            server, child = socket.socketpair()
            with server, child, ThreadPoolExecutor() as pool:
                worker = pool.submit(serve_fixture_execution, server, owner, scope)
                result = request_execution(child, HEALTH, {})
                worker.result(timeout=10)
            receipt = result.pop("d004_receipt")
            self.assertEqual(result, {"status": "healthy", "source": "d004-offline-fixture"})
            owner.seal(scope)
            self.assertEqual(owner.snapshot(scope), [(receipt, digest(result))])
