"""Synthetic task-owned workspace reads and exit cleanup through local D004."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from factory_core.result import ResultBinding
from mac_companion.d004_local import (
    cancel_local_task, claim_local_task, invoke_local, read_local_result, read_workspace_input,
    register_local_task,
)
from mac_companion.supervisor import get_task, task_events


def git(path, *args):
    return subprocess.check_output(["git", "-C", str(path), *args],
                                   stderr=subprocess.DEVNULL, text=True).strip()


def create(root, name, branch):
    task = root / "workspaces" / name
    repo = task / "repo"
    repo.mkdir(parents=True)
    git(repo, "init", "-b", branch)
    (repo / "source.txt").write_text(name)
    git(repo, "add", "source.txt")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-m", "Add synthetic input")
    (task / "scratch").mkdir()
    (task / "evidence").mkdir()
    (task / "evidence" / "result.txt").write_text("retain " + name)
    (task / "scratch" / "temp.txt").write_text("remove " + name)
    return task, git(repo, "rev-parse", "HEAD")


def register(root, name, branch, commit, names):
    db = root / "tasks.sqlite3"
    pin = register_local_task(
        db, {"schema_version": "1", "task_id": name, "tool": "companion.health",
             "parameters": {}, "expires_at": "2099-01-01T00:00:00Z",
             "max_tool_calls": 1, "max_runtime_minutes": 1},
        project_id="workspace-fixture", source_commit_sha=commit, now=1000,
        workspace={"branch": branch, "read": ["source.txt"], "remove": names},
    )
    return claim_local_task(db, task_id=name, payload_sha256=pin["payload_sha256"],
                            workspace_id=name, clock=lambda: 1000)


class LocalWorkspaceTests(unittest.TestCase):
    def test_task_bound_read_and_idempotent_cancel(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            a, a_commit = create(root, "task-a", "branch-a")
            b, b_commit = create(root, "task-b", "branch-b")
            for wrong in ("../task-b/scratch/temp.txt", "../evidence/result.txt"):
                with self.assertRaisesRegex(ValueError, "filename"):
                    register(root, "task-a", "branch-a", a_commit, [wrong])
            (a / "scratch" / "unavailable").mkdir()
            owner, scope = register(root, "task-a", "branch-a", a_commit, ["temp.txt", "unavailable"])
            peer, peer_scope = register(root, "task-b", "branch-b", b_commit, ["temp.txt"])
            self.assertEqual(read_workspace_input(owner, scope, branch="branch-a",
                                                  filename="source.txt"), b"task-a")
            with self.assertRaisesRegex(ValueError, "outside"):
                read_workspace_input(owner, scope, branch="branch-b", filename="source.txt")
            with self.assertRaisesRegex(ValueError, "scope"):
                read_workspace_input(owner, peer_scope, branch="branch-a", filename="source.txt")
            with self.assertRaises(ValueError):
                read_workspace_input(owner, scope, branch="branch-a", filename="../evidence/result.txt")
            for task in (a, b):
                (task / "evidence").chmod(0o700)
            with patch("mac_companion.d004_local.companion_health", return_value={"status": "healthy"}):
                invoke_local(owner, scope, "companion.health", {}, result_store=a / "evidence")
            owner.seal(scope)
            db = root / "tasks.sqlite3"
            self.assertEqual(cancel_local_task(owner, scope, actor_id="fixture-owner"), {
                "task_id": "task-a", "status": "cancelled", "cleanup": "retry_required",
                "pending": ["unavailable"],
            })
            self.assertFalse((a / "scratch" / "temp.txt").exists())
            self.assertEqual((a / "evidence" / "result.txt").read_bytes(), b"retain task-a")
            self.assertEqual(get_task(db, "task-a", read_only=True)["status"], "cancelled")
            self.assertEqual(get_task(db, "task-b", read_only=True)["status"], "running")
            cold = subprocess.check_output([
                sys.executable, "-B", "-c",
                "from pathlib import Path; import json, sys; "
                "from mac_companion.supervisor import get_task; "
                "print(json.dumps({task_id: get_task(Path(sys.argv[1]), task_id, "
                "read_only=True)['status'] for task_id in ('task-a', 'task-b')}))",
                str(db),
            ], text=True)
            self.assertEqual(json.loads(cold), {"task-a": "cancelled", "task-b": "running"})
            saved = read_local_result(db, a / "evidence",
                                      binding=ResultBinding("workspace-fixture", "task-a", 1, a_commit))
            self.assertEqual(json.loads(saved)["status"], "healthy")
            self.assertEqual(read_workspace_input(peer, peer_scope, branch="branch-b",
                                                  filename="source.txt"), b"task-b")
            self.assertEqual((b / "scratch" / "temp.txt").read_bytes(), b"remove task-b")
            with patch("mac_companion.d004_local.companion_health", return_value={"status": "healthy"}):
                invoke_local(peer, peer_scope, "companion.health", {}, result_store=b / "evidence")
            peer.seal(peer_scope)
            self.assertEqual(json.loads(read_local_result(
                db, b / "evidence", binding=ResultBinding("workspace-fixture", "task-b", 1, b_commit),
            ))["status"], "healthy")
            (a / "scratch" / "unavailable").rmdir()
            for _ in range(2):
                self.assertEqual(cancel_local_task(owner, scope, actor_id="fixture-owner")["cleanup"],
                                 "complete")
            events = task_events(db, "task-a")
            self.assertEqual(sum(event["event_type"] == "cancelled" for event in events), 1)
