import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from d004_contract.receipt_scope import digest
from mac_companion.d004_execution import ExecutionDenied
from mac_companion.d004_local import claim_local_task, invoke_local, register_local_task
from mac_companion.d004_owner import D004AttemptOwner
from mac_companion.supervisor import get_task
from tests.d004_execution_fixture import DOC, active_task


class LocalTaskTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.ledger = Path(directory) / "tasks.sqlite3"
        self.approval = {
            "schema_version": "1", "task_id": "LOCAL-001",
            "tool": "companion.eda.doc_api",
            "parameters": {"class_name": "PCB_PrimitiveComponent", "method_name": "getAll"},
            "expires_at": datetime.fromtimestamp(1100, timezone.utc).isoformat(),
            "max_tool_calls": 1, "max_runtime_minutes": 1,
        }

    def register(self):
        return register_local_task(self.ledger, self.approval, project_id="m6-eda-agent",
                                   source_commit_sha="a" * 40, now=1000)

    def claim(self, pin, now=1000):
        return claim_local_task(self.ledger, task_id=pin["task_id"], workspace_id="test",
                                payload_sha256=pin["payload_sha256"], clock=lambda: now)

    def test_exact_parameters_are_copied_and_canonicalized(self):
        pin = self.register()
        params = self.approval["parameters"]
        params["method_name"] = "replacement"
        owner, scope = self.claim(pin)
        with patch("mac_companion.d004_local.run_readonly_operation", return_value=DOC) as cli:
            with self.assertRaisesRegex(ExecutionDenied, "D004_CALL_NOT_ADMITTED"):
                invoke_local(owner, scope, self.approval["tool"], params)
            cli.assert_not_called()
            self.assertEqual(owner.read_receipts(scope), [])
            approved = {"method_name": "getAll", "class_name": params["class_name"]}
            output = invoke_local(owner, scope, self.approval["tool"], approved)
            cli.assert_called_once_with("eda.doc_api", approved)
        self.assertEqual(output["d004_receipt"]["call"]["parameters_sha256"], digest(approved))

    def test_claim_checks_pin_expiry_and_backend(self):
        pin = self.register()
        with self.assertRaisesRegex(ValueError, "pin"):
            self.claim(dict(pin, payload_sha256="0" * 64))
        with self.assertRaisesRegex(ValueError, "expired"):
            self.claim(pin, now=1100)
        _, scope = self.claim(pin)
        with self.assertRaisesRegex(ValueError, "first claim"):
            self.claim(pin)
        legacy = D004AttemptOwner(self.ledger, pin["task_id"], 1, clock=lambda: 1000)
        with self.assertRaisesRegex(ValueError, "backend"):
            legacy.reserve(scope, self.approval["tool"], self.approval["parameters"])

        binding, _ = active_task(self.ledger)
        with self.assertRaisesRegex(ValueError, "pin"):
            self.claim(get_task(self.ledger, binding["task_id"]))

    def test_executor_failure_persists_failure_and_spends_slot(self):
        owner, scope = self.claim(self.register())
        with patch("mac_companion.d004_local.run_readonly_operation", side_effect=OSError) as cli:
            with self.assertRaisesRegex(ExecutionDenied, "D004_TOOL_FAILED"):
                invoke_local(owner, scope, self.approval["tool"], self.approval["parameters"])
            with self.assertRaisesRegex(ExecutionDenied, "D004_CALL_NOT_ADMITTED"):
                invoke_local(owner, scope, self.approval["tool"], self.approval["parameters"])
            cli.assert_called_once()
        owner.seal(scope)
        (receipt, result_digest), = owner.snapshot(scope)
        self.assertEqual(receipt["call"]["status"], "local_error")
        self.assertIsNone(result_digest)

    def test_invalid_approval_has_no_ledger(self):
        self.approval["parameters"]["method_name"] = "invalid input"
        with self.assertRaisesRegex(ValueError, "invalid method_name"):
            self.register()
        self.assertFalse(self.ledger.exists())
