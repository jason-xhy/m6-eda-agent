import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mac_companion import d004_workspace


class D004WorkspaceWhiteboxTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.tasks = root / "tasks.sqlite3"
        self.task = root / "workspaces" / "task-a"
        self.repo = self.task / "repo"
        self.repo.mkdir(parents=True)
        self.scratch = self.task / "scratch"
        self.scratch.mkdir()
        self.spec = {"branch": "work-a", "read": ["source.txt"], "remove": []}

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", str(self.repo), *args], text=True, stderr=subprocess.DEVNULL,
        ).strip()

    def read(self, commit, branch="work-a", name="source.txt"):
        return d004_workspace.read(self.tasks, "task-a", self.spec, commit, branch, name)

    def clean(self, *names):
        return d004_workspace.cleanup(self.tasks, "task-a", {**self.spec, "remove": list(names)})

    def test_real_git_branch_commit_and_input(self):
        self.git("init", "-b", "work-a")
        source = self.repo / "source.txt"
        source.write_bytes(b"actual file from task-a\n")
        self.git("add", "source.txt")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "-m", "Add input")
        commit = self.git("rev-parse", "HEAD")
        self.assertEqual(self.read(commit), b"actual file from task-a\n")
        with self.assertRaisesRegex(ValueError, "outside"):
            self.read(commit, name="other.txt")
        with self.assertRaisesRegex(ValueError, "outside"):
            self.read(commit, branch="work-b")
        with self.assertRaisesRegex(ValueError, "identity differs"):
            self.read("0" * 40)
        self.git("switch", "-c", "work-b")
        with self.assertRaisesRegex(ValueError, "identity differs"):
            self.read(commit)
        self.git("switch", "--detach", commit)
        with self.assertRaisesRegex(ValueError, "identity is unavailable"):
            self.read(commit)
        self.git("switch", "work-a")
        source.write_bytes(b"a" * 65_537)
        with self.assertRaisesRegex(ValueError, "size bound"):
            self.read(commit)
        source.unlink()
        os.mkfifo(source)
        with self.assertRaisesRegex(ValueError, "regular file"):
            self.read(commit)

    def test_partial_cleanup_error_preserves_evidence_and_can_retry(self):
        first = self.scratch / "first.txt"
        second = self.scratch / "second.txt"
        first.write_bytes(b"remove now")
        second.write_bytes(b"remove later")
        evidence = self.task / "evidence"
        evidence.mkdir()
        saved = evidence / "second.txt"
        saved.write_bytes(b"retain")
        unlink = os.unlink

        def fail_second(path, *, dir_fd):
            if path == second.name:
                raise PermissionError("fixture unlink")
            return unlink(path, dir_fd=dir_fd)

        names = (first.name, second.name, "missing.txt")
        with patch.object(d004_workspace.os, "unlink", side_effect=fail_second):
            self.assertEqual(self.clean(*names), {"cleanup": "retry_required", "pending": [second.name]})
        self.assertFalse(first.exists())
        self.assertEqual(second.read_bytes(), b"remove later")
        self.assertEqual(self.clean(*names), {"cleanup": "complete", "pending": []})
        self.assertFalse(second.exists())
        self.assertEqual(saved.read_bytes(), b"retain")

    def test_cleanup_handles_empty_missing_and_nonregular_scratch(self):
        (self.scratch / "directory").mkdir()
        self.assertEqual(self.clean(), {"cleanup": "complete", "pending": []})
        self.assertEqual(self.clean("directory"), {"cleanup": "retry_required", "pending": ["directory"]})
        (self.scratch / "directory").rmdir()
        self.scratch.rmdir()
        self.assertEqual(self.clean("directory"), {"cleanup": "retry_required", "pending": ["directory"]})

    def test_declaration_rejects_invalid_shape_duplicate_and_escape(self):
        self.assertEqual(d004_workspace.validate(self.spec), self.spec)
        for declaration, message in (
            ({}, "declaration"),
            ({**self.spec, "branch": ""}, "declaration"),
            ({**self.spec, "read": "source.txt"}, "list"),
            ({**self.spec, "read": ["source.txt", "source.txt"]}, "duplicate"),
            ({**self.spec, "remove": ["../evidence/keep"]}, "filename"),
        ):
            with self.subTest(declaration=declaration), self.assertRaisesRegex(ValueError, message):
                d004_workspace.validate(declaration)
