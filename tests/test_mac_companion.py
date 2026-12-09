import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch, Mock

from mac_companion.protocol import parse_task, TaskError
from mac_companion.runner import execute_manifest


def manifest(**overrides):
    data = {
        "schema_version": "1",
        "task_id": "H001-API-001",
        "operation": "eda.doc_api",
        "parameters": {"class_name": "SCH_PrimitiveComponent", "method_name": "getAll"},
        "requested_by_commit": "a" * 40,
        "mode": "read_only",
        "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
    }
    data.update(overrides)
    return json.dumps(data).encode()


class ProtocolTests(unittest.TestCase):
    def test_accepts_allowlisted_manifest(self):
        task, digest = parse_task(manifest())
        self.assertEqual(task["task_id"], "H001-API-001")
        self.assertEqual(len(digest), 64)

    def test_rejects_shell_injection_as_unknown_operation(self):
        with self.assertRaises(TaskError):
            parse_task(manifest(operation="shell.exec", parameters={"cmd": "touch /tmp/pwned"}))

    def test_rejects_extra_fields(self):
        with self.assertRaises(TaskError):
            parse_task(manifest(extra_command="rm -rf /"))

    def test_rejects_invalid_identifier(self):
        with self.assertRaises(TaskError):
            parse_task(manifest(parameters={"class_name": "X; touch /tmp/pwned"}))

    def test_rejects_expired_task(self):
        expiry = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        with self.assertRaises(TaskError):
            parse_task(manifest(expires_at=expiry))

    def test_rejects_write_mode(self):
        with self.assertRaises(TaskError):
            parse_task(manifest(mode="write"))


class RunnerTests(unittest.TestCase):
    def test_fixed_argv_no_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox, outbox, cli = root / "task.json", root / "result.json", root / "fake-cli"
            cli.write_text("placeholder")
            inbox.write_bytes(manifest())
            fake = Mock(returncode=0, stdout='{"ok":true}', stderr="")
            with patch("mac_companion.runner.subprocess.run", return_value=fake) as run:
                result = execute_manifest(inbox, outbox, cli=str(cli))
            self.assertEqual(result["status"], "success")
            args, kwargs = run.call_args
            self.assertIn("doc", args[0])
            self.assertFalse(kwargs["shell"])
            self.assertEqual(kwargs["cwd"], "/")

    def test_replay_rejected_before_cli_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox, outbox, ledger, cli = root/"task.json", root/"result.json", root/"ledger.sqlite", root/"cli"
            cli.write_text("placeholder")
            inbox.write_bytes(manifest())
            with sqlite3.connect(ledger) as db:
                db.execute("CREATE TABLE tasks (task_id TEXT PRIMARY KEY, task_digest TEXT NOT NULL, status TEXT NOT NULL, claimed_at TEXT NOT NULL)")
                db.execute("INSERT INTO tasks VALUES (?, ?, ?, ?)", ("H001-API-001", "b"*64, "completed", "now"))
            with patch("mac_companion.runner.subprocess.run") as run:
                result = execute_manifest(inbox, outbox, cli=str(cli), ledger=ledger)
            self.assertEqual(result["status"], "rejected_or_error")
            self.assertIn("already claimed", result["error"])
            run.assert_not_called()

    def test_malformed_sqlite_ledger_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox, outbox, ledger, cli = root/"task.json", root/"result.json", root/"ledger.sqlite", root/"cli"
            cli.write_text("placeholder")
            inbox.write_bytes(manifest())
            ledger.write_text("not a sqlite database")
            with patch("mac_companion.runner.subprocess.run") as run:
                result = execute_manifest(inbox, outbox, cli=str(cli), ledger=ledger)
            self.assertEqual(result["status"], "rejected_or_error")
            run.assert_not_called()

    def test_output_redacts_home_and_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox, outbox, cli = root/"task.json", root/"result.json", root/"cli"
            cli.write_text("placeholder")
            inbox.write_bytes(manifest())
            fake = Mock(returncode=0, stdout=f"{Path.home()} token=secret123", stderr="")
            with patch("mac_companion.runner.subprocess.run", return_value=fake):
                result = execute_manifest(inbox, outbox, cli=str(cli))
            self.assertNotIn(str(Path.home()), result["stdout_redacted"])
            self.assertNotIn("secret123", result["stdout_redacted"])
            self.assertIn("<REDACTED>", result["stdout_redacted"])
