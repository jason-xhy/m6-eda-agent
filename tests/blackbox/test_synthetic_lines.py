"""Public local CLI lifecycle for the approved synthetic count task."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mac_companion import supervisor


OBJECTIVE = (
    "Count nonempty lines in input.txt; only write this task's result.json "
    "inside its temporary output directory."
)


class SyntheticLinesTests(unittest.TestCase):
    def test_two_commissions_bind_distinct_checks_to_the_same_input(self):
        raw = bytes.fromhex("7265640a0a626c75650a")
        with tempfile.TemporaryDirectory() as directory:
            for mode, expected in (("nonempty", 2), ("lf_terminated", 3)):
                with self.subTest(mode=mode):
                    root = Path(directory) / mode
                    root.mkdir(mode=0o700)
                    source = root / "input.txt"
                    source.write_bytes(raw)
                    task_id = f"factory-commission-{mode}"
                    resource_scope = {"read": "input.txt", "write": "output/result.json"}
                    commission = {"objective": f"Count records by {mode}",
                                  "acceptance_criteria": [mode],
                                  "constraints": {"preserve_input": True},
                                  "resources": resource_scope,
                                  "allowed_tools": ["read_bound_input", "publish_result"]}

                    def cli(stage, *options, code=0):
                        process = subprocess.run([
                            sys.executable, "-B", "-m", "mac_companion", "--synthetic-lines",
                            stage, "--task-root", str(root), "--task-id", task_id, *options,
                        ], capture_output=True, text=True, check=False)
                        self.assertEqual(process.returncode, code, process.stderr)
                        return process.stderr if code == 2 else json.loads(process.stdout)

                    outside = {**commission, "resources": {**resource_scope, "write": "../result.json"}}
                    self.assertIn("scope", cli("plan", "--commission", json.dumps(outside), code=2))
                    extra = {**commission, "allowed_tools": ["read_bound_input", "publish_result", "shell"]}
                    self.assertIn("scope", cli("plan", "--commission", json.dumps(extra), code=2))
                    self.assertFalse((root / "tasks.sqlite3").exists())
                    plan = cli("plan", "--commission", json.dumps(commission))
                    task = supervisor.get_task(root / "tasks.sqlite3", task_id, include_payload=True, read_only=True)
                    self.assertEqual(task["payload"]["commission"], commission)
                    self.assertEqual(task["objective"], commission["objective"])
                    self.assertEqual(task["acceptance_criteria"], [mode])
                    self.assertEqual(task["payload"]["plan"], plan["plan"])
                    self.assertEqual(plan["check"]["kind"], {
                        "nonempty": "count_nonempty_utf8_lines_v1",
                        "lf_terminated": "count_lf_terminated_utf8_records_v1",
                    }[mode])
                    self.assertEqual(plan["check"]["input_sha256"], hashlib.sha256(raw).hexdigest())
                    cli("run")
                    output = root / "output"
                    self.assertEqual((output / "result.json").read_bytes(), f'{{"count":{expected}}}\n'.encode())
                    for count in (2, 3):
                        artifact = output / f"count-{count}.json"
                        artifact.write_bytes(f'{{"count":{count}}}\n'.encode())
                        accepted = count == expected
                        checked = cli("check", "--artifact", artifact.name, code=0 if accepted else 1)
                        self.assertEqual(checked["accepted"], accepted)
                        self.assertEqual(checked["task_id"], task_id)
                        self.assertEqual(checked["payload_sha256"], plan["payload_sha256"])
                    self.assertEqual(source.read_bytes(), raw)

    def test_plan_execute_and_check_same_spec_from_cold_processes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, raw, count in (("original", b"red\n\nblue\n", 2), ("changed", b"a\r\nb\nc", 3)):
                with self.subTest(input=name):
                    task_root = root / name
                    task_root.mkdir(mode=0o700)
                    task_id = f"factory-section-2-4-lines-{name}"
                    source = task_root / "input.txt"
                    source.write_bytes(raw)

                    def cli(stage, *options, code=0):
                        process = subprocess.run(
                            [sys.executable, "-B", "-m", "mac_companion", "--synthetic-lines",
                             stage, "--task-root", str(task_root), "--task-id", task_id, *options],
                            capture_output=True, text=True, check=False,
                        )
                        self.assertEqual(process.returncode, code, process.stderr)
                        return json.loads(process.stdout) if code != 2 else process.stderr

                    plan = cli("plan", "--objective", OBJECTIVE)
                    task = supervisor.get_task(task_root / "tasks.sqlite3", task_id, include_payload=True)
                    self.assertEqual(plan["plan"], ["read_bound_input", "count_nonempty_utf8_lines",
                                                    "publish_result"])
                    self.assertEqual(task["payload"]["check"], plan["check"])
                    self.assertEqual(plan["check"]["input_sha256"], hashlib.sha256(raw).hexdigest())
                    run = cli("run")
                    self.assertEqual(cli("run"), run)
                    output = task_root / "output"
                    self.assertEqual(sorted(path.name for path in output.iterdir()), ["result.json"])
                    result = output / "result.json"
                    self.assertEqual(result.read_bytes(), f'{{"count":{count}}}\n'.encode())
                    self.assertEqual(stat_mode(output), 0o700)
                    accepted = cli("check")
                    wrong = output / "wrong.json"
                    wrong.write_bytes(f'{{"count":{count + 1}}}\n'.encode())
                    rejected = cli("check", "--artifact", "wrong.json", code=1)
                    self.assertTrue(accepted["accepted"])
                    self.assertFalse(rejected["accepted"])
                    for observation in (run, accepted, rejected):
                        self.assertEqual(observation["task_id"], task_id)
                        self.assertEqual(observation["payload_sha256"], task["payload_sha256"])
                    self.assertEqual(source.read_bytes(), raw)
                    self.assertIn("basename", cli("check", "--artifact", "../input.txt", code=2))
                    source.write_bytes(raw + b"another\n")
                    self.assertIn("differs", cli("check", code=2))


def stat_mode(path):
    return os.stat(path).st_mode & 0o777
