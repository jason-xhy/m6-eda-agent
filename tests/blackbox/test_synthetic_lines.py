"""Public local CLI lifecycle for the approved synthetic count task."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

from mac_companion import supervisor


OBJECTIVE = (
    "Count nonempty lines in input.txt; only write this task's result.json "
    "inside its temporary output directory."
)


class SyntheticLinesTests(unittest.TestCase):
    def test_wal_initialization_contention_preserves_ownership_verdict(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "input.txt").write_bytes(b"red\n\nblue\n")
            ledger = root / "tasks.sqlite3"
            with closing(sqlite3.connect(ledger)) as blocker:
                blocker.execute("CREATE TABLE fixture (value INTEGER)")
                blocker.execute("BEGIN")
                blocker.execute("SELECT * FROM fixture").fetchall()
                args = [sys.executable, "-B", "-m", "tests.blackbox.test_synthetic_lines"]
                with subprocess.Popen([*args, str(root), "first"], stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, text=True) as first, \
                        subprocess.Popen([*args, str(root), "second"], stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, text=True) as second:
                    try:
                        deadline = time.monotonic() + 5
                        while time.monotonic() < deadline:
                            if all((root / f"{name}.busy").exists() for name in ("first", "second")):
                                break
                            time.sleep(0.005)
                        self.assertTrue(all((root / f"{name}.busy").exists()
                                            for name in ("first", "second")))
                    finally:
                        blocker.rollback()
                    receipts = []
                    for name, process in (("first", first), ("second", second)):
                        out, err = process.communicate(timeout=15)
                        receipts.append({"task_id": name, "exit": process.returncode,
                                         "out": out, "err": err})
            print(json.dumps({"wal_initialization": receipts}))
            self.assertEqual(sorted(row["exit"] for row in receipts), [0, 2], receipts)
            loser = next(row for row in receipts if row["exit"] == 2)
            winner = next(row for row in receipts if row["exit"] == 0)
            self.assertIn("task root ownership conflict", loser["err"])
            self.assertEqual([row["task_id"] for row in supervisor.list_tasks(ledger)],
                             [winner["task_id"]])

    def test_lock_and_invalid_storage_are_not_ownership_conflicts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "input.txt").write_bytes(b"one\n")
            ledger = root / "tasks.sqlite3"
            with closing(sqlite3.connect(ledger)) as blocker:
                blocker.execute("CREATE TABLE fixture (value INTEGER)")
                blocker.execute("BEGIN")
                blocker.execute("SELECT * FROM fixture").fetchall()
                locked = subprocess.run(
                    [sys.executable, "-B", "-m", "tests.blackbox.test_synthetic_lines",
                     str(root), "locked"], capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(locked.returncode, 2, locked.stderr)
                self.assertIn("SQLITE_BUSY: database is locked", locked.stderr)
                self.assertNotIn("ownership conflict", locked.stderr)
                self.assertTrue((root / "locked.busy").exists())
                blocker.rollback()
            marker = b"not a SQLite database" * 200
            ledger.write_bytes(marker)
            invalid = subprocess.run(
                [sys.executable, "-B", "-m", "mac_companion", "--synthetic-lines", "plan",
                 "--task-root", str(root), "--task-id", "invalid", "--objective", OBJECTIVE],
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(invalid.returncode, 2, invalid.stderr)
            self.assertIn("SQLITE_NOTADB: file is not a database", invalid.stderr)
            self.assertNotIn("ownership conflict", invalid.stderr)
            self.assertEqual(ledger.read_bytes(), marker)
            self.assertFalse((root / "output").exists())
            print(json.dumps({"independent_lock": {"exit": locked.returncode, "err": locked.stderr},
                              "invalid_storage": {"exit": invalid.returncode, "err": invalid.stderr}}))

    def test_concurrent_plans_assign_the_root_to_one_task(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.txt"
            source.write_bytes(b"red\n\nblue\n")

            def cli_args(task_id, stage, *options):
                return [sys.executable, "-B", "-m", "mac_companion", "--synthetic-lines",
                        stage, "--task-root", str(root), "--task-id", task_id, *options]

            task_ids = ("contender-a", "contender-b")
            def start_plan(task_id):
                return subprocess.Popen(cli_args(task_id, "plan", "--objective", OBJECTIVE),
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

            with start_plan(task_ids[0]) as first, start_plan(task_ids[1]) as second:
                plans = dict(zip(task_ids, (first, second)))
                errors = {key: process.communicate(timeout=20)[1] for key, process in plans.items()}
            self.assertEqual(sorted(process.returncode for process in plans.values()), [0, 2], errors)
            winner = next(key for key, process in plans.items() if process.returncode == 0)
            loser = next(key for key in task_ids if key != winner)
            self.assertIn("task root ownership conflict", errors[loser])
            ledger = root / "tasks.sqlite3"
            self.assertIsNotNone(supervisor.get_task(ledger, winner, read_only=True))
            self.assertIsNone(supervisor.get_task(ledger, loser, read_only=True))
            first = subprocess.check_output(cli_args(winner, "run"))
            self.assertEqual(subprocess.check_output(cli_args(winner, "run")), first)
            check = subprocess.check_output(cli_args(winner, "check"))
            self.assertTrue(json.loads(check)["accepted"])
            self.assertEqual((root / "output" / "result.json").read_bytes(), b'{"count":2}\n')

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


if __name__ == "__main__":
    from mac_companion.__main__ import synthetic_lines_main

    root_path, identity = sys.argv[1:]
    connect = sqlite3.connect

    class ObserveWal(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            if sql != "PRAGMA journal_mode=WAL":
                return super().execute(sql, *args, **kwargs)
            # Expose the real lock result before SQLite's normal busy wait.
            timeout = super().execute("PRAGMA busy_timeout").fetchone()[0]
            super().execute("PRAGMA busy_timeout=0")
            try:
                return super().execute(sql, *args, **kwargs)
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                    (Path(root_path) / f"{identity}.busy").touch()
                raise
            finally:
                super().execute(f"PRAGMA busy_timeout={timeout}")

    def observed_connect(*args, **kwargs):
        return connect(*args, **kwargs, factory=ObserveWal)

    sqlite3.connect = observed_connect
    sys.argv = [sys.argv[0], "--synthetic-lines", "plan", "--task-root", root_path,
                "--task-id", identity, "--objective", OBJECTIVE]
    raise SystemExit(synthetic_lines_main())
