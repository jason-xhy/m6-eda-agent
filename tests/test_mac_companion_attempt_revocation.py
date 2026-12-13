"""Whitebox tests for mid-run attempt revocation and late-result isolation."""
from __future__ import annotations

import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from d004_contract.receipt_scope import attempt_scope, canonical_bytes, digest
from factory_core.result import ResultBinding
from mac_companion import supervisor as s
from mac_companion.ci_evidence import Policy
from mac_companion.d004_execution import ExecutionDenied, ExecutionGuard
from mac_companion.d004_local import LOCAL_BACKEND, read_local_result
from mac_companion.d004_owner import D004AttemptOwner
from mac_companion.d004_receipts import read_scope
from mac_companion.d004_result_store import body_path, save_body
from mac_companion.evaluator_attestation import generate_keypair
from tests.d004_execution_fixture import ARGS, DOC, active_task
from tests.governance_fixture import RULES_SHA256, arch_report, attest
from tests.test_mac_companion_iteration_gate import reports


class AttemptRevocationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "state.db"
        self.priv, self.pub = generate_keypair()
        s.configure_governance_policy(
            self.db,
            project_id="demo",
            rules_sha256=RULES_SHA256,
            evaluators={"key-1": ("evaluator-a", self.pub.hex())},
        )
        s.configure_ci_policy(self.db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))

    def _create_and_claim(self, task_id: str = "REV-ATT-1", *, max_attempts: int = 3) -> dict:
        s.create_task(
            self.db, task_id=task_id, project_id="demo", kind="engineering",
            title=task_id, objective="obj", acceptance_criteria=["ok"],
            max_attempts=max_attempts, now=100,
        )
        return s.claim_next(self.db, builder_id="builder-a", workspace_id="wt-b", now=101, lease_seconds=300)

    def test_validation_and_inactive_task_errors(self):
        with self.assertRaisesRegex(s.SupervisorError, "invalid task_id"):
            s.revoke_attempt(self.db, task_id="x", expected_attempt=1, reason_code="STOP_NOW", actor_id="owner")
        with self.assertRaisesRegex(s.SupervisorError, "invalid expected_attempt"):
            s.revoke_attempt(self.db, task_id="REV-1", expected_attempt=0, reason_code="STOP_NOW", actor_id="owner")
        with self.assertRaisesRegex(s.SupervisorError, "invalid expected_attempt"):
            s.revoke_attempt(self.db, task_id="REV-1", expected_attempt=True, reason_code="STOP_NOW", actor_id="owner")
        with self.assertRaisesRegex(s.SupervisorError, "invalid revocation reason_code"):
            s.revoke_attempt(self.db, task_id="REV-1", expected_attempt=1, reason_code="bad", actor_id="owner")
        with self.assertRaisesRegex(s.SupervisorError, "invalid actor_id"):
            s.revoke_attempt(self.db, task_id="REV-1", expected_attempt=1, reason_code="STOP_NOW", actor_id="builder")
        with self.assertRaisesRegex(s.SupervisorError, "unknown task_id"):
            s.revoke_attempt(self.db, task_id="REV-MISSING", expected_attempt=1, reason_code="STOP_NOW", actor_id="owner")

        s.create_task(
            self.db, task_id="REV-READY", project_id="demo", kind="engineering",
            title="ready", objective="obj", acceptance_criteria=["ok"], now=100,
        )
        with self.assertRaisesRegex(s.SupervisorError, "not active"):
            s.revoke_attempt(self.db, task_id="REV-READY", expected_attempt=1, reason_code="STOP_NOW", actor_id="owner")

        with self.assertRaisesRegex(s.SupervisorError, "invalid task_id"):
            s.check_attempt_active(self.db, task_id="x", attempt=1, builder_id="builder-a", workspace_id="wt-b")
        with self.assertRaisesRegex(s.SupervisorError, "invalid attempt"):
            s.check_attempt_active(self.db, task_id="REV-READY", attempt=0, builder_id="builder-a", workspace_id="wt-b")
        with self.assertRaisesRegex(s.SupervisorError, "invalid builder_id"):
            s.check_attempt_active(self.db, task_id="REV-READY", attempt=1, builder_id="", workspace_id="wt-b")
        with self.assertRaisesRegex(s.SupervisorError, "invalid workspace_id"):
            s.check_attempt_active(self.db, task_id="REV-READY", attempt=1, builder_id="builder-a", workspace_id="")
        with self.assertRaisesRegex(s.SupervisorError, "unknown task_id"):
            s.check_attempt_active(self.db, task_id="REV-MISSING", attempt=1, builder_id="builder-a", workspace_id="wt-b")
        with self.assertRaisesRegex(s.SupervisorError, "inactive or expired"):
            s.check_attempt_active(self.db, task_id="REV-READY", attempt=1, builder_id="builder-a", workspace_id="wt-b", now=101)

    def test_revoke_running_attempt_idempotency_and_late_isolation(self):
        self._create_and_claim("REV-RUN-1")
        active = s.check_attempt_active(
            self.db, task_id="REV-RUN-1", attempt=1,
            builder_id="builder-a", workspace_id="wt-b", now=105,
        )
        self.assertEqual(active["attempt"], 1)

        rev = s.revoke_attempt(
            self.db, task_id="REV-RUN-1", expected_attempt=1,
            reason_code="POLICY_ABORT", actor_id="owner-1", now=110,
        )
        self.assertEqual(rev["reason_code"], "POLICY_ABORT")
        self.assertEqual(rev["builder_id"], "builder-a")
        # Idempotent with same reason, rejected with conflicting reason
        rev_again = s.revoke_attempt(
            self.db, task_id="REV-RUN-1", expected_attempt=1,
            reason_code="POLICY_ABORT", actor_id="owner-2", now=111,
        )
        self.assertEqual(rev_again, rev)
        with self.assertRaisesRegex(s.SupervisorError, "attempt already revoked"):
            s.revoke_attempt(
                self.db, task_id="REV-RUN-1", expected_attempt=1,
                reason_code="OTHER_REASON", actor_id="owner-2", now=112,
            )

        task = s.get_task(self.db, "REV-RUN-1")
        self.assertEqual(task["status"], "interrupted")
        self.assertEqual(task["last_error_code"], "ATTEMPT_REVOKED")
        self.assertIsNone(task["builder_id"])
        self.assertIsNone(task["lease_until"])

        with self.assertRaisesRegex(s.SupervisorError, "attempt lease revoked"):
            s.check_attempt_active(
                self.db, task_id="REV-RUN-1", attempt=1,
                builder_id="builder-a", workspace_id="wt-b", now=113,
            )
        with self.assertRaisesRegex(s.SupervisorError, "lease is not owned or has expired"):
            s.heartbeat(self.db, task_id="REV-RUN-1", builder_id="builder-a", now=114)
        with self.assertRaisesRegex(s.SupervisorError, "lease is not owned or has expired"):
            s.save_checkpoint(self.db, task_id="REV-RUN-1", builder_id="builder-a", checkpoint={"step": 1}, now=114)

        late_ev = reports(attempt=1)
        late_ev["architecture_review"] = arch_report("builder", "builder-a", "wt-b", "REV-RUN-1", 1, "a" * 40)
        with self.assertRaisesRegex(s.SupervisorError, "attempt lease revoked; late submission rejected"):
            s.submit_for_evaluation(self.db, task_id="REV-RUN-1", builder_id="builder-a", evidence=late_ev, now=115)

        # Even if reconciled & claimed as attempt 2, zombie builder and attempt-1 evidence are still rejected.
        s.reconcile_interrupted(self.db, task_id="REV-RUN-1", decision="resume", actor_id="owner-1", now=116)
        s.claim_next(self.db, builder_id="builder-b", workspace_id="wt-b2", now=117, lease_seconds=300)
        with self.assertRaisesRegex(s.SupervisorError, "lease is not owned or has expired"):
            s.submit_for_evaluation(self.db, task_id="REV-RUN-1", builder_id="builder-a", evidence=late_ev, now=118)
        with self.assertRaisesRegex(s.SupervisorError, "different attempt"):
            s.submit_for_evaluation(self.db, task_id="REV-RUN-1", builder_id="builder-b", evidence=late_ev, now=118)
        with self.assertRaisesRegex(s.SupervisorError, "revoked attempt cannot enter evaluation"):
            s.verify_iteration_ci(self.db, task_id="REV-RUN-1", attempt=1, role="builder", run_id=10, now=119)

    def test_revoke_awaiting_evaluation_blocks_ci_and_evaluate_task(self):
        self._create_and_claim("REV-EVAL-1")
        bev = reports(attempt=1)
        bev["architecture_review"] = arch_report("builder", "builder-a", "wt-b", "REV-EVAL-1", 1, "a" * 40)
        s.submit_for_evaluation(self.db, task_id="REV-EVAL-1", builder_id="builder-a", evidence=bev, now=102)

        s.revoke_attempt(
            self.db, task_id="REV-EVAL-1", expected_attempt=1,
            reason_code="STALE_ATTEMPT", actor_id="owner-1", now=103,
        )
        with self.assertRaisesRegex(s.SupervisorError, "revoked attempt cannot enter evaluation"):
            s.verify_iteration_ci(self.db, task_id="REV-EVAL-1", attempt=1, role="builder", run_id=20, now=104)

        eev = reports(role="eval", attempt=1)
        eev["architecture_review"] = arch_report("evaluator", "evaluator-a", "wt-e", "REV-EVAL-1", 1, "a" * 40)
        att = attest(
            self.priv, "key-1", project_id="demo", task_id="REV-EVAL-1", attempt=1,
            candidate_commit="a" * 40, evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="passed", evidence=eev,
        )
        with self.assertRaisesRegex(s.SupervisorError, "revoked attempt cannot enter evaluation"):
            s.evaluate_task(
                self.db, task_id="REV-EVAL-1", evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-e", verdict="passed", evidence=eev,
                now=105, attestation=att,
            )

    def test_d004_admitted_inflight_call_keeps_receipt_while_new_calls_blocked(self):
        d004_db = self.db.parent / "d004_tasks.sqlite3"
        _, scope = active_task(d004_db, limit=3)
        owner = D004AttemptOwner(d004_db, "FIXTURE-001", 1, clock=lambda: 1000)
        guard = ExecutionGuard(owner)

        def execute_inflight():
            s.revoke_attempt(
                d004_db, task_id="FIXTURE-001", expected_attempt=1,
                reason_code="MIDRUN_ABORT", actor_id="owner-1", now=1001,
            )
            with self.assertRaises(ExecutionDenied):
                guard.invoke(scope, "companion.eda.doc_api", ARGS, lambda: DOC)
            return DOC

        result = guard.invoke(scope, "companion.eda.doc_api", ARGS, execute_inflight)
        self.assertEqual(read_scope(d004_db, scope), [result["d004_receipt"]])
        with closing(sqlite3.connect(d004_db)) as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM d004_admissions WHERE scope=?", (scope,)).fetchone()[0]
        self.assertEqual(cnt, 1)

    def test_sealed_d004_result_remains_cold_readable_after_revoke_and_attempt2_claim(self):
        d004_db = self.db.parent / "d004_cold.sqlite3"
        store = self.db.parent / "store_cold"
        store.mkdir(mode=0o700)
        payload = {
            "session_backend": LOCAL_BACKEND,
            "manifest_sha256": "c" * 64,
            "source_commit_sha": "a" * 40,
            "mode": "read_only",
            "allowed_tools": ["companion.eda.doc_api"],
            "expires_at": "2099-01-01T00:00:00Z",
            "max_tool_calls": 2,
            "max_runtime_minutes": 10,
            "approved_call": {"tool": "companion.eda.doc_api", "parameters_sha256": digest(ARGS)},
        }
        s.create_task(
            d004_db, task_id="D004-COLD-1", project_id="demo", kind="engineering",
            title="cold read", objective="test", acceptance_criteria=["ok"],
            payload=payload, required_capabilities=["companion.eda.doc_api"],
            max_attempts=2, now=1000,
        )
        s.claim_next(d004_db, builder_id="builder-a", workspace_id="wt-a", now=1001, lease_seconds=300)
        scope = attempt_scope("D004-COLD-1", 1, "c" * 64, "a" * 40)
        owner = D004AttemptOwner(d004_db, "D004-COLD-1", 1, clock=lambda: 1002, backend=LOCAL_BACKEND)
        res = ExecutionGuard(owner).invoke(scope, "companion.eda.doc_api", ARGS, lambda: DOC)
        save_body(body_path(store, scope, res["d004_receipt"]["call"]["call_id_sha256"]), DOC)
        owner.seal(scope)

        s.revoke_attempt(d004_db, task_id="D004-COLD-1", expected_attempt=1, reason_code="STOP", actor_id="owner", now=1003)
        s.reconcile_interrupted(d004_db, task_id="D004-COLD-1", decision="resume", actor_id="owner", now=1004)
        s.claim_next(d004_db, builder_id="builder-b", workspace_id="wt-b", now=1005, lease_seconds=300)

        cold = read_local_result(d004_db, store, binding=ResultBinding("demo", "D004-COLD-1", 1, "a" * 40))
        self.assertEqual(cold, canonical_bytes(DOC))
