import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch, Mock

from mac_companion.protocol import parse_task, TaskError
from mac_companion.runner import execute_manifest, _claim_task, _complete_task, _mark_task_executed, _mark_task_published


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

    def test_rejects_duplicate_json_keys(self):
        raw = manifest().decode().replace('"mode": "read_only",', '"mode": "read_only", "mode": "write",')
        with self.assertRaisesRegex(TaskError, "duplicate"):
            parse_task(raw.encode())

    def test_rejects_non_string_operation(self):
        with self.assertRaises(TaskError):
            parse_task(manifest(operation=[]))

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

    def test_accepts_fixed_cli_help_operations(self):
        for operation in ("eda.invoke_help", "eda.functions_help"):
            task, _ = parse_task(manifest(operation=operation, parameters={}))
            self.assertEqual(task["operation"], operation)

    def test_rejects_parameters_for_cli_help(self):
        with self.assertRaises(TaskError):
            parse_task(manifest(operation="eda.invoke_help", parameters={"code": "return 1"}))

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

    def test_invoke_help_uses_fixed_argv(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox, outbox, cli = root / "task.json", root / "result.json", root / "fake-cli"
            cli.write_text("placeholder")
            inbox.write_bytes(manifest(operation="eda.invoke_help", parameters={}))
            fake = Mock(returncode=0, stdout="invoke help", stderr="")
            with patch("mac_companion.runner.subprocess.run", return_value=fake) as run:
                result = execute_manifest(inbox, outbox, cli=str(cli))
            self.assertEqual(result["status"], "success")
            self.assertEqual(run.call_args.args[0][1:], ["invoke", "--help"])

    def test_functions_help_uses_fixed_argv(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox, outbox, cli = root / "task.json", root / "result.json", root / "fake-cli"
            cli.write_text("placeholder")
            inbox.write_bytes(manifest(operation="eda.functions_help", parameters={}))
            fake = Mock(returncode=0, stdout="functions help", stderr="")
            with patch("mac_companion.runner.subprocess.run", return_value=fake) as run:
                result = execute_manifest(inbox, outbox, cli=str(cli))
            self.assertEqual(result["status"], "success")
            self.assertEqual(run.call_args.args[0][1:], ["functions", "--help"])

    def test_replay_rejected_before_cli_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox, outbox, ledger, cli = root/"task.json", root/"result.json", root/"ledger.sqlite", root/"cli"
            cli.write_text("placeholder")
            inbox.write_bytes(manifest())
            with closing(sqlite3.connect(ledger)) as db, db:
                db.execute("CREATE TABLE tasks (task_id TEXT PRIMARY KEY, task_digest TEXT NOT NULL, status TEXT NOT NULL, claimed_at TEXT NOT NULL)")
                db.execute("INSERT INTO tasks VALUES (?, ?, ?, ?)", ("H001-API-001", hashlib.sha256(inbox.read_bytes()).hexdigest(), "completed", "now"))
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

    def test_ledger_connections_close_on_success_and_failure(self):
        class TrackedConnection(sqlite3.Connection):
            closed = False

            def close(self):
                super().close()
                self.closed = True

        original_connect = sqlite3.connect
        connections = []

        def connect(*args, **kwargs):
            db = original_connect(*args, factory=TrackedConnection, **kwargs)
            connections.append(db)
            return db

        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "ledger.sqlite"
            broken = Path(tmp) / "broken.sqlite"
            broken.write_text("not sqlite")
            with patch("mac_companion.runner.sqlite3.connect", side_effect=connect):
                _claim_task(ledger, "H001-API-001", "a" * 64)
                _complete_task(ledger, "H001-API-001")
                with self.assertRaises(TaskError):
                    _claim_task(ledger, "H001-API-001", "a" * 64)
                with self.assertRaises(sqlite3.DatabaseError):
                    _claim_task(broken, "H001-API-002", "a" * 64)
            self.assertEqual(len(connections), 4)
            self.assertTrue(all(db.closed for db in connections))
            with closing(original_connect(ledger)) as db:
                self.assertEqual(db.execute("SELECT status FROM tasks").fetchone()[0], "completed")

    def test_legacy_ledger_schema_is_migrated_and_replay_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "ledger.sqlite"
            with closing(sqlite3.connect(ledger)) as db, db:
                db.execute("CREATE TABLE tasks (task_id TEXT PRIMARY KEY, task_digest TEXT NOT NULL, status TEXT NOT NULL, claimed_at TEXT NOT NULL)")
            claim = _claim_task(ledger, "H001-API-002", "a" * 64)
            self.assertEqual(claim["status"], "claimed")
            with closing(sqlite3.connect(ledger)) as db:
                columns = {row[1] for row in db.execute("PRAGMA table_info(tasks)")}
            self.assertIn("result_path", columns)
            self.assertIn("result_sha256", columns)

    def test_executed_task_can_resume_publication_without_reexecution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "ledger.sqlite"
            result_path = root / "result.json"
            result_path.write_text('{"task_id":"H001-API-003"}')
            from mac_companion.runner import _reserve_publication, _sha
            _claim_task(ledger, "H001-API-003", "b" * 64)
            _mark_task_executed(ledger, "H001-API-003", result_path, _sha(result_path.read_bytes()))
            claim = _claim_task(ledger, "H001-API-003", "b" * 64)
            self.assertEqual(claim["status"], "executed")
            self.assertEqual(Path(claim["result_path"]), result_path)
            self.assertEqual(claim["result_sha256"], _sha(result_path.read_bytes()))
            with self.assertRaises(TaskError):
                _mark_task_published(ledger, "H001-API-003")
            self.assertTrue(_reserve_publication(ledger, "H001-API-003"))
            self.assertFalse(_reserve_publication(ledger, "H001-API-003"))
            _mark_task_published(ledger, "H001-API-003")
            with self.assertRaises(TaskError):
                _claim_task(ledger, "H001-API-003", "b" * 64)

    def test_execute_manifest_does_not_rerun_saved_result_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inbox, outbox, ledger, cli = root/"task.json", root/"result.json", root/"ledger.sqlite", root/"cli"
            cli.write_text("placeholder")
            inbox.write_bytes(manifest())
            digest = hashlib.sha256(inbox.read_bytes()).hexdigest()
            _claim_task(ledger, "H001-API-001", digest)
            saved = root / "saved.json"
            saved.write_text('{"status":"success"}')
            from mac_companion.runner import _mark_task_executed, _sha
            _mark_task_executed(ledger, "H001-API-001", saved, _sha(saved.read_bytes()))
            with patch("mac_companion.runner.subprocess.run") as run:
                result = execute_manifest(inbox, outbox, cli=str(cli), ledger=ledger)
            self.assertEqual(result["status"], "rejected_or_error")
            run.assert_not_called()
