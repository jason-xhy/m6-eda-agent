"""Blackbox end-to-end test for post-completion evidence invalidation propagation."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mac_companion import supervisor as s
from mac_companion.ci_evidence import Policy
from tests.governance_fixture import arch_report, attest, pin_policy
from tests.test_mac_companion_iteration_gate import reports


class EvidenceInvalidationBlackboxTests(unittest.TestCase):
    def test_invalidation_blocks_downstream_chain_via_public_api(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "supervisor.sqlite3"
            priv = pin_policy(db, "demo", evaluator_id="evaluator-a")
            s.configure_ci_policy(db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))

            s.create_task(db, task_id="STEP-1", project_id="demo", kind="engineering",
                          title="step 1", objective="complete", acceptance_criteria=["ok"], now=100)
            s.create_task(db, task_id="STEP-2", project_id="demo", kind="engineering",
                          title="step 2", objective="wait", acceptance_criteria=["ok"],
                          depends_on=["STEP-1"], now=100)
            s.create_task(db, task_id="STEP-3", project_id="demo", kind="engineering",
                          title="step 3", objective="wait", acceptance_criteria=["ok"],
                          depends_on=["STEP-2"], now=100)

            s.claim_next(db, builder_id="builder-a", workspace_id="wt-b", now=101)
            bev = reports()
            bev["architecture_review"] = arch_report("builder", "builder-a", "wt-b", "STEP-1", 1, "a" * 40)
            s.submit_for_evaluation(db, task_id="STEP-1", builder_id="builder-a", evidence=bev, now=102)
            for rid, role in ((101, "builder"), (102, "evaluator")):
                with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval")):
                    s.verify_iteration_ci(db, task_id="STEP-1", attempt=1, role=role, run_id=rid, now=103)
            eev = reports(role="eval")
            eev["architecture_review"] = arch_report("evaluator", "evaluator-a", "wt-e", "STEP-1", 1, "a" * 40)
            att = attest(
                priv, "eval-key-1", project_id="demo", task_id="STEP-1", attempt=1,
                candidate_commit="a" * 40, evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-e", verdict="passed", evidence=eev,
            )
            self.assertEqual(
                s.evaluate_task(db, task_id="STEP-1", evaluator_id="evaluator-a",
                                evaluator_workspace_id="wt-e", verdict="passed",
                                evidence=eev, now=104, attestation=att)["status"],
                "completed",
            )
            self.assertEqual(s.get_task(db, "STEP-2")["status"], "ready")
            self.assertEqual(s.get_task(db, "STEP-3")["status"], "queued")

            rec = s.invalidate_evidence(
                db, task_id="STEP-1", reason_code="AUDIT_REVOKED",
                evidence_ref="case://r0-001", actor_id="owner", now=105,
            )
            self.assertEqual(s.get_task(db, "STEP-1")["status"], "completed")
            self.assertEqual(s.get_task(db, "STEP-1")["evidence_invalidations"], [rec])
            self.assertEqual(s.get_task(db, "STEP-2")["status"], "blocked")
            self.assertEqual(s.get_task(db, "STEP-3")["status"], "blocked")
            self.assertEqual(s.get_task(db, "STEP-2")["last_error_code"], "UPSTREAM_EVIDENCE_INVALIDATED")
