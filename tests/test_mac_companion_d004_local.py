import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from d004_contract.receipt_scope import attempt_scope, digest
from mac_companion.d004_execution import ExecutionDenied
from mac_companion.d004_local import claim_local_task, evaluate_local_task, invoke_local, register_local_task
from mac_companion.d004_owner import D004AttemptOwner
from mac_companion.d004_receipts import seal_scope
from mac_companion import supervisor as s
from mac_companion.ci_evidence import Policy
from mac_companion.supervisor import cancel_task, get_task
from tests.d004_execution_fixture import DOC, active_task
from tests.governance_fixture import arch_report, attest, pin_policy
from tests.test_mac_companion_iteration_gate import reports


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

    def test_evaluation_binds_authoritative_body_before_unlocking_dependents(self):
        cases = {
            "normal": None,
            "missing-body": "authoritative result body is missing",
            "replaced-body": "result body digest mismatch",
            "missing-builder": "Builder result reference is required",
            "missing-review": "Evaluator result reference is required",
            "wrong-binding": "Evaluator result reference binding mismatch",
            "wrong-digest": "Evaluator result digest differs",
            "missing-reader": "trusted result reader is required",
            "no-ci": "requires verified CI evidence",
            "negative": None,
        }
        for case, error in cases.items():
            with self.subTest(case=case), TemporaryDirectory() as directory:
                root = Path(directory)
                self.ledger = root / "tasks.sqlite3"
                store = root / "bodies"
                store.mkdir(mode=0o700)
                pin = register_local_task(
                    self.ledger, self.approval, project_id="m6-eda-agent",
                    source_commit_sha="a" * 40, now=1000,
                    require_actual_tool_result=case == "missing-builder",
                )
                task = pin["task_id"]
                s.create_task(self.ledger, task_id="DEPENDENT-001", project_id="m6-eda-agent",
                              kind="engineering", title="dependent", objective="run after acceptance",
                              acceptance_criteria=["result accepted"], depends_on=[task], now=1000)
                owner, scope = self.claim(pin)
                with patch("mac_companion.d004_local.run_readonly_operation", return_value=DOC):
                    invoke_local(owner, scope, self.approval["tool"], self.approval["parameters"],
                                 result_store=store)
                owner.seal(scope)
                reference = {"project_id": "m6-eda-agent", "task_id": task, "attempt": 1,
                             "candidate": "a" * 40, "result_sha256": digest(DOC)}
                builder = reports()
                builder["architecture_review"] = arch_report(
                    "builder", "d004-local", get_task(self.ledger, task)["workspace_id"],
                    task, 1, "a" * 40,
                )
                review = reports(role="eval")
                review["architecture_review"] = arch_report(
                    "evaluator", "reviewer", "review", task, 1, "a" * 40,
                )
                if case != "missing-builder":
                    builder["actual_tool_result"] = dict(reference)
                if case not in {"missing-review", "negative"}:
                    review["actual_tool_result"] = dict(reference)
                if case == "wrong-binding":
                    review["actual_tool_result"]["attempt"] = 2
                if case == "wrong-digest":
                    review["actual_tool_result"]["result_sha256"] = "0" * 64
                s.submit_for_evaluation(self.ledger, task_id=task, builder_id="d004-local",
                                        evidence=builder, now=1001)
                priv = pin_policy(self.ledger, "m6-eda-agent", evaluator_id="reviewer")
                if case not in {"no-ci", "negative"}:
                    s.configure_ci_policy(self.ledger, project_id="m6-eda-agent",
                                          policy=Policy("example/factory", 41, "b" * 40))
                    for run, role, evidence in ((1, "builder", builder), (2, "evaluator", review)):
                        with patch.object(s, "verify_run", return_value=evidence):
                            s.verify_iteration_ci(self.ledger, task_id=task, attempt=1, role=role,
                                                  run_id=run, now=1002)
                body, = store.iterdir()
                if case == "missing-body":
                    body.unlink()
                elif case == "replaced-body":
                    body.write_bytes(body.read_bytes() + b" ")
                verdict = "rejected" if case == "negative" else "passed"
                att = attest(
                    priv, "eval-key-1", project_id="m6-eda-agent", task_id=task,
                    attempt=1, candidate_commit="a" * 40, evaluator_id="reviewer",
                    evaluator_workspace_id="review", verdict=verdict, evidence=review,
                )
                kwargs = dict(task_id=task, evaluator_id="reviewer", evaluator_workspace_id="review",
                              verdict=verdict, evidence=review, now=1003, attestation=att)
                if error:
                    with self.assertRaisesRegex(s.SupervisorError, error):
                        if case == "missing-reader":
                            s.evaluate_task(self.ledger, **kwargs)
                        else:
                            evaluate_local_task(self.ledger, store, **kwargs)
                    self.assertEqual(get_task(self.ledger, task)["status"], "awaiting_evaluation")
                    self.assertNotIn("evaluated", [event["event_type"]
                                                   for event in s.task_events(self.ledger, task)])
                    dependent_status = "queued"
                else:
                    result = evaluate_local_task(self.ledger, store, **kwargs)
                    self.assertEqual(result["status"], "failed" if case == "negative" else "completed")
                    dependent_status = "blocked" if case == "negative" else "ready"
                self.assertEqual(get_task(self.ledger, "DEPENDENT-001")["status"], dependent_status)

    def test_lease_boundary_preserves_receipts_and_rejects_new_calls(self):
        for completed_at in (1059.5, 1060, 1061):
            with self.subTest(completed_at=completed_at):
                self.approval["task_id"] = f"LOCAL-{int(completed_at)}"
                self.approval["max_tool_calls"] = 2
                pin = self.register()
                owner, scope = self.claim(pin)
                now = 1059
                owner.clock = lambda: now
                tool, params = self.approval["tool"], self.approval["parameters"]

                def complete(*args):
                    nonlocal now
                    now = completed_at
                    return DOC

                with patch("mac_companion.d004_local.run_readonly_operation", side_effect=complete) as cli:
                    output = invoke_local(owner, scope, tool, params)
                    if completed_at >= 1060:
                        with self.assertRaisesRegex(ExecutionDenied, "D004_CALL_NOT_ADMITTED"):
                            invoke_local(owner, scope, tool, params)
                    cli.assert_called_once_with("eda.doc_api", params)
                self.assertIsNone(owner.snapshot(scope))
                owner.seal(scope)
                reopened = D004AttemptOwner(self.ledger, pin["task_id"], 1, backend="local_a")
                self.assertEqual(reopened.snapshot(scope), [(output["d004_receipt"], digest(DOC))])

    def test_expired_seal_rollback_and_in_flight_drain(self):
        owner, scope = self.claim(self.register())
        tool, params = self.approval["tool"], self.approval["parameters"]
        reservation = owner.reserve(scope, tool, params)
        owner.clock = lambda: 1061

        def fail_after_insert(db, key):
            seal_scope(db, key)
            raise RuntimeError("injected seal failure")

        with patch("mac_companion.d004_owner.seal_scope", side_effect=fail_after_insert):
            with self.assertRaisesRegex(RuntimeError, "injected seal failure"):
                owner.seal(scope)
        receipt = owner.finish(scope, reservation, DOC)
        self.assertIsNone(owner.snapshot(scope))
        owner.seal(scope)
        self.assertEqual(owner.snapshot(scope), [(receipt, digest(DOC))])

        # A successful seal can precede the terminal receipt for an admitted call.
        self.approval["task_id"] = "LOCAL-DRAIN"
        owner, scope = self.claim(self.register())
        reservation = owner.reserve(scope, tool, params)
        owner.clock = lambda: 1061
        owner.seal(scope)
        self.assertIsNone(owner.snapshot(scope))
        receipt = owner.finish(scope, reservation, DOC)
        self.assertEqual(owner.snapshot(scope), [(receipt, digest(DOC))])

    def test_expired_seal_preserves_scope_status_and_legacy_checks(self):
        pin = self.register()
        payload = get_task(self.ledger, pin["task_id"], include_payload=True)["payload"]
        scope = attempt_scope(pin["task_id"], 1, payload["manifest_sha256"], payload["source_commit_sha"])
        owner = D004AttemptOwner(self.ledger, pin["task_id"], 1, backend="local_a", clock=lambda: 1061)
        with self.assertRaisesRegex(ValueError, "inactive"):
            owner.seal(scope)
        owner, scope = self.claim(pin)
        owner.clock = lambda: 1061
        with self.assertRaisesRegex(ValueError, "scope"):
            owner.seal("0" * 64)
        cancel_task(self.ledger, task_id=pin["task_id"], actor_id="test",
                    now=1061, expected_running_attempt=1)
        with self.assertRaisesRegex(ValueError, "inactive"):
            owner.seal(scope)
        self.assertIsNone(owner.snapshot(scope))

        binding, scope = active_task(self.ledger, lease=60)
        legacy = D004AttemptOwner(self.ledger, binding["task_id"], 1, clock=lambda: 1061)
        with self.assertRaisesRegex(ValueError, "attempt expired"):
            legacy.seal(scope)
        self.assertIsNone(legacy.snapshot(scope))
