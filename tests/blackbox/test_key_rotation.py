"""Blackbox end-to-end test for Evaluator key rotation and revocation via public API."""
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


class KeyRotationBlackboxTests(unittest.TestCase):
    def test_pin_complete_rotate_revoke_and_complete_with_new_key(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "supervisor.sqlite3"
            priv1, pub1 = generate_keypair()
            priv2, pub2 = generate_keypair()

            s.configure_governance_policy(
                db, project_id="demo", rules_sha256=RULES_SHA256,
                evaluators={"key-1": ("evaluator-a", pub1.hex())},
            )
            s.configure_ci_policy(db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))

            # Complete TASK-A with key-1
            s.create_task(db, task_id="TASK-A", project_id="demo", kind="engineering",
                          title="A", objective="o", acceptance_criteria=["ok"], now=100)
            s.create_task(db, task_id="TASK-B", project_id="demo", kind="engineering",
                          title="B", objective="o", acceptance_criteria=["ok"],
                          depends_on=["TASK-A"], now=100)
            s.claim_next(db, builder_id="builder-a", workspace_id="wt-b", now=101)
            ba = reports()
            ba["architecture_review"] = arch_report("builder", "builder-a", "wt-b", "TASK-A", 1, "a" * 40)
            s.submit_for_evaluation(db, task_id="TASK-A", builder_id="builder-a", evidence=ba, now=102)
            for rid, role in ((101, "builder"), (102, "evaluator")):
                with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval")):
                    s.verify_iteration_ci(db, task_id="TASK-A", attempt=1, role=role, run_id=rid, now=103)
            ea = reports(role="eval")
            ea["architecture_review"] = arch_report("evaluator", "evaluator-a", "wt-e", "TASK-A", 1, "a" * 40)
            att_a = attest(priv1, "key-1", project_id="demo", task_id="TASK-A", attempt=1,
                           candidate_commit="a" * 40, evaluator_id="evaluator-a",
                           evaluator_workspace_id="wt-e", verdict="passed", evidence=ea)
            self.assertEqual(
                s.evaluate_task(db, task_id="TASK-A", evaluator_id="evaluator-a",
                                evaluator_workspace_id="wt-e", verdict="passed",
                                evidence=ea, now=104, attestation=att_a)["status"],
                "completed",
            )
            self.assertEqual(s.get_task(db, "TASK-B")["status"], "ready")

            # Rotate to key-2 and revoke key-1 with invalidation
            s.rotate_evaluator_key(
                db, project_id="demo", new_key_id="key-2",
                evaluator_id="evaluator-a", public_key=pub2.hex(),
                actor_id="owner", now=105,
            )
            s.revoke_evaluator_key(
                db, project_id="demo", key_id="key-1",
                reason_code="ROUTINE_ROTATION", actor_id="owner",
                invalidate_signed_completions=True, now=106,
            )
            self.assertEqual(len(s.get_task(db, "TASK-A")["evidence_invalidations"]), 1)
            self.assertEqual(s.get_task(db, "TASK-B")["status"], "blocked")

            # Complete TASK-C with key-2
            s.create_task(db, task_id="TASK-C", project_id="demo", kind="engineering",
                          title="C", objective="o", acceptance_criteria=["ok"], now=107)
            s.claim_next(db, builder_id="builder-a", workspace_id="wt-b", now=108)
            bc = reports()
            bc["architecture_review"] = arch_report("builder", "builder-a", "wt-b", "TASK-C", 1, "a" * 40)
            s.submit_for_evaluation(db, task_id="TASK-C", builder_id="builder-a", evidence=bc, now=109)
            for rid, role in ((103, "builder"), (104, "evaluator")):
                with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval")):
                    s.verify_iteration_ci(db, task_id="TASK-C", attempt=1, role=role, run_id=rid, now=110)
            ec = reports(role="eval")
            ec["architecture_review"] = arch_report("evaluator", "evaluator-a", "wt-e", "TASK-C", 1, "a" * 40)
            att_c = attest(priv2, "key-2", project_id="demo", task_id="TASK-C", attempt=1,
                           candidate_commit="a" * 40, evaluator_id="evaluator-a",
                           evaluator_workspace_id="wt-e", verdict="passed", evidence=ec)
            self.assertEqual(
                s.evaluate_task(db, task_id="TASK-C", evaluator_id="evaluator-a",
                                evaluator_workspace_id="wt-e", verdict="passed",
                                evidence=ec, now=111, attestation=att_c)["status"],
                "completed",
            )
