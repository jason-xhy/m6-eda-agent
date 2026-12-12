"""Blackbox end-to-end test for mid-run revocation, late submission isolation, and attempt 2 completion."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mac_companion import supervisor as s
from mac_companion.ci_evidence import Policy
from mac_companion.evaluator_attestation import generate_keypair
from tests.governance_fixture import RULES_SHA256, arch_report, attest
from tests.test_mac_companion_iteration_gate import reports


class MidrunRevocationBlackboxTests(unittest.TestCase):
    def test_midrun_revoke_blocks_zombie_and_allows_reconciled_attempt_two(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "supervisor.sqlite3"
            priv, pub = generate_keypair()
            s.configure_governance_policy(
                db, project_id="demo", rules_sha256=RULES_SHA256,
                evaluators={"key-1": ("evaluator-a", pub.hex())},
            )
            s.configure_ci_policy(db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))

            s.create_task(
                db, task_id="TASK-REV-BB", project_id="demo", kind="engineering",
                title="Midrun Revoke", objective="verify isolation", acceptance_criteria=["ok"],
                max_attempts=2, now=100,
            )
            c1 = s.claim_next(db, builder_id="builder-zombie", workspace_id="wt-z", now=101)
            self.assertEqual(c1["attempt_count"], 1)

            s.revoke_attempt(
                db, task_id="TASK-REV-BB", expected_attempt=1,
                reason_code="OPERATOR_ABORT", actor_id="owner", now=102,
            )

            # Zombie builder cannot submit attempt 1
            z_ev = reports(attempt=1)
            z_ev["architecture_review"] = arch_report("builder", "builder-zombie", "wt-z", "TASK-REV-BB", 1, "a" * 40)
            with self.assertRaisesRegex(s.SupervisorError, "revoked"):
                s.submit_for_evaluation(db, task_id="TASK-REV-BB", builder_id="builder-zombie", evidence=z_ev, now=103)

            # Reconcile -> resume -> attempt 2 completes cleanly
            s.reconcile_interrupted(db, task_id="TASK-REV-BB", decision="resume", actor_id="owner", now=104)
            c2 = s.claim_next(db, builder_id="builder-clean", workspace_id="wt-c", now=105)
            self.assertEqual(c2["attempt_count"], 2)

            b2 = reports(attempt=2)
            b2["architecture_review"] = arch_report("builder", "builder-clean", "wt-c", "TASK-REV-BB", 2, "a" * 40)
            s.submit_for_evaluation(db, task_id="TASK-REV-BB", builder_id="builder-clean", evidence=b2, now=106)
            for rid, role in ((201, "builder"), (202, "evaluator")):
                with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval", attempt=2)):
                    s.verify_iteration_ci(db, task_id="TASK-REV-BB", attempt=2, role=role, run_id=rid, now=107)

            e2 = reports(role="eval", attempt=2)
            e2["architecture_review"] = arch_report("evaluator", "evaluator-a", "wt-e", "TASK-REV-BB", 2, "a" * 40)
            att2 = attest(
                priv, "key-1", project_id="demo", task_id="TASK-REV-BB", attempt=2,
                candidate_commit="a" * 40, evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-e", verdict="passed", evidence=e2,
            )
            done = s.evaluate_task(
                db, task_id="TASK-REV-BB", evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-e", verdict="passed", evidence=e2,
                now=108, attestation=att2,
            )
            self.assertEqual(done["status"], "completed")
            self.assertEqual(done["attempt_count"], 2)
