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
