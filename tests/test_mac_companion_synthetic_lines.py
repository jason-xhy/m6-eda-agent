from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mac_companion import supervisor, synthetic_lines
from mac_companion.__main__ import main


class SyntheticLinesWhiteboxTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(directory)
        self.source = self.root / "input.txt"
        self.source.write_bytes(b"red\n\nblue\n")
        self.output = self.root / "output"
        self.result = self.output / "result.json"

    def operate(self, action, **kwargs):
        return synthetic_lines.operate(action, self.root, "synthetic-whitebox", **kwargs)

    def plan(self):
        return self.operate("plan", objective=synthetic_lines.OBJECTIVE)

    def cli(self, stage, *options, task_id="synthetic-whitebox"):
        args = ["mac_companion", "--synthetic-lines", stage,
                "--task-root", str(self.root), "--task-id", task_id, *options]
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", args), redirect_stdout(stdout), redirect_stderr(stderr):
            code = main()
        return code, stdout.getvalue(), stderr.getvalue()

    def test_cli_validates_commission_and_reports_artifact_verdict(self):
        request = {"objective": "Count LF-terminated records",
                   "acceptance_criteria": ["lf_terminated"],
                   "constraints": {"preserve_input": True},
                   "resources": {"read": "input.txt", "write": "output/result.json"},
                   "allowed_tools": ["read_bound_input", "publish_result"]}
        encoded = json.dumps(request)
        for stage, raw in (("plan", "{"), ("plan", "[]"), ("run", encoded)):
            with self.subTest(stage=stage, raw=raw):
                code, stdout, stderr = self.cli(stage, "--commission", raw)
                self.assertEqual((code, stdout), (2, ""))
                self.assertTrue(stderr)
        self.assertFalse((self.root / "tasks.sqlite3").exists())
        code, stdout, _ = self.cli("plan", "--commission", encoded)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout)["commission"], request)
        self.assertEqual(self.cli("run")[0], 0)
        self.assertEqual(self.result.read_bytes(), b'{"count":3}\n')
        self.assertEqual(self.cli("check")[0], 0)
        (self.output / "control.json").write_bytes(b'{"count":2}\n')
        code, stdout, _ = self.cli("check", "--artifact", "control.json")
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(stdout)["accepted"])

    def test_cli_preserves_old_single_task_and_refuses_old_mixed_root(self):
        ledger = self.root / "tasks.sqlite3"
        payload = synthetic_lines._spec(self.source.read_bytes(), synthetic_lines.NONEMPTY, None)

        def register_legacy(task_id):
            supervisor.create_task(ledger, task_id=task_id, project_id=synthetic_lines.PROJECT,
                                   kind="validation", title="Legacy task",
                                   objective=synthetic_lines.OBJECTIVE, acceptance_criteria=["count"],
                                   payload=payload)

        register_legacy("synthetic-whitebox")
        self.assertEqual(self.cli("run")[0], 0)
        self.assertEqual(self.cli("check")[0], 0)
        register_legacy("legacy-peer")
        original_rows = supervisor.list_tasks(ledger)
        original_artifact = self.result.read_bytes(), self.result.stat().st_ino
        for task_id in ("synthetic-whitebox", "legacy-peer"):
            for stage in ("run", "check"):
                with self.subTest(task_id=task_id, stage=stage):
                    code, stdout, stderr = self.cli(stage, task_id=task_id)
                    self.assertEqual((code, stdout), (2, ""))
                    self.assertIn("task root ownership conflict", stderr)
        code, stdout, stderr = self.cli("plan", "--objective", synthetic_lines.OBJECTIVE,
                                       task_id="new-peer")
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("task root ownership conflict", stderr)
        self.assertEqual(supervisor.list_tasks(ledger), original_rows)
        self.assertEqual((self.result.read_bytes(), self.result.stat().st_ino), original_artifact)

    def test_persisted_spec_binds_input_and_changed_input_preserves_result(self):
        plan = self.plan()
        task = supervisor.get_task(self.root / "tasks.sqlite3", "synthetic-whitebox",
                                   include_payload=True, read_only=True)
        self.assertEqual(task["payload_sha256"], plan["payload_sha256"])
        self.assertEqual(task["payload"]["check"], plan["check"])
        self.assertEqual(plan["check"]["input_sha256"],
                         hashlib.sha256(b"red\n\nblue\n").hexdigest())
        self.operate("run")
        self.source.write_bytes(b"green\n")
        for action in ("run", "check"):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "differs"):
                self.operate(action)
        self.assertEqual(self.result.read_bytes(), b'{"count":2}\n')

    def test_existing_identical_result_survives_retry(self):
        self.plan()
        first = self.operate("run")
        inode = self.result.stat().st_ino
        self.assertEqual(self.operate("run"), first)
        self.assertEqual(self.result.stat().st_ino, inode)
        self.assertEqual(list(self.output.iterdir()), [self.result])

    def test_existing_different_result_is_preserved(self):
        self.plan()
        self.output.mkdir(mode=0o700)
        self.result.write_bytes(b'{"count":9}\n')
        with self.assertRaisesRegex(ValueError, "different result"):
            self.operate("run")
        self.assertEqual(self.result.read_bytes(), b'{"count":9}\n')
        self.assertEqual(list(self.output.iterdir()), [self.result])

    def test_failed_sync_leaves_no_staged_or_published_result(self):
        self.plan()
        with patch.object(synthetic_lines.os, "fsync", side_effect=OSError("fixture sync")):
            with self.assertRaisesRegex(OSError, "fixture sync"):
                self.operate("run")
        self.assertEqual(list(self.output.iterdir()), [])
        self.operate("run")
        self.assertEqual(self.result.read_bytes(), b'{"count":2}\n')

    def test_check_reads_both_artifacts(self):
        self.plan()
        self.operate("run")
        wrong = self.output / "wrong.json"
        wrong.write_bytes(b'{"count":1}\n')
        self.assertTrue(self.operate("check")["accepted"])
        self.assertFalse(self.operate("check", artifact=wrong.name)["accepted"])
        self.assertEqual(self.result.read_bytes(), b'{"count":2}\n')
        self.assertEqual(wrong.read_bytes(), b'{"count":1}\n')
        with self.assertRaisesRegex(ValueError, "basename"):
            self.operate("check", artifact="../outside.json")

    def test_rejects_bad_input_and_objective(self):
        with self.assertRaisesRegex(ValueError, "objective"):
            self.operate("plan", objective="unsupported")
        self.source.write_bytes(b"x" * (synthetic_lines.LIMIT + 1))
        with self.assertRaisesRegex(ValueError, "size bound"):
            self.plan()
        self.source.unlink()
        os.mkfifo(self.source)
        with self.assertRaisesRegex(ValueError, "regular file"):
            self.plan()

    def test_rejects_unregistered_task_and_nonprivate_root(self):
        self.plan()
        with self.assertRaisesRegex(ValueError, "unknown synthetic line count task"):
            synthetic_lines.operate("run", self.root, "unregistered")
        self.root.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "0700"):
            self.plan()

    def test_structured_lf_count_and_persisted_metadata(self):
        commission = {"objective": "Count LF-terminated records",
                      "acceptance_criteria": ["lf_terminated"],
                      "constraints": {"preserve_input": True},
                      "resources": {"read": "input.txt", "write": "output/result.json"},
                      "allowed_tools": ["read_bound_input", "publish_result"]}
        for request, message in (({**commission, "objective": " "}, "objective"),
                                 ({**commission, "acceptance_criteria": ["unknown"]}, "criterion"),
                                 ({**commission, "constraints": {"preserve_input": 1}}, "scope")):
            with self.subTest(request=request), self.assertRaisesRegex(ValueError, message):
                self.operate("plan", commission=request)
        self.source.write_bytes(b"red\r\n\nblue")
        self.operate("plan", commission=commission)
        self.operate("run")
        self.assertEqual(self.result.read_bytes(), b'{"count":2}\n')
        task = supervisor.get_task(self.root / "tasks.sqlite3", "synthetic-whitebox",
                                   include_payload=True, read_only=True)
        with patch.object(supervisor, "get_task", return_value={**task, "constraints": {}}):
            with self.assertRaisesRegex(ValueError, "commission differs"):
                self.operate("check")
        self.assertTrue(self.operate("check")["accepted"])
