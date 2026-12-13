"""Whitebox tests for post-completion evidence invalidation and transitive propagation."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from mac_companion import supervisor as s
from mac_companion.ci_evidence import Policy
from tests.governance_fixture import arch_report, attest, pin_policy
from tests.test_mac_companion_iteration_gate import reports


class EvidenceInvalidationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "state.db"
        self.priv = pin_policy(self.db, "demo", evaluator_id="evaluator-a")
        s.configure_ci_policy(self.db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))

    def _complete_task(self, task_id: str, *, project_id: str = "demo",
                       depends_on: list[str] | None = None, run_base: int = 10,
                       priv: bytes | None = None):
        if s.get_task(self.db, task_id) is None:
            s.create_task(
                self.db, task_id=task_id, project_id=project_id, kind="engineering",
                title=task_id, objective="obj", acceptance_criteria=["ok"],
                depends_on=depends_on, now=100,
            )
        s.claim_next(self.db, builder_id="builder-a", workspace_id="wt-b", now=101)
        bev = reports()
        bev["architecture_review"] = arch_report("builder", "builder-a", "wt-b", task_id, 1, "a" * 40)
        s.submit_for_evaluation(self.db, task_id=task_id, builder_id="builder-a", evidence=bev, now=102)
        for offset, role in ((0, "builder"), (1, "evaluator")):
            with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval")):
                s.verify_iteration_ci(self.db, task_id=task_id, attempt=1, role=role,
                                      run_id=run_base + offset, now=103)
        eev = reports(role="eval")
        eev["architecture_review"] = arch_report("evaluator", "evaluator-a", "wt-e", task_id, 1, "a" * 40)
        key = self.priv if priv is None else priv
        att = attest(
            key, "eval-key-1", project_id=project_id, task_id=task_id, attempt=1,
            candidate_commit="a" * 40, evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="passed", evidence=eev,
        )
        return s.evaluate_task(
            self.db, task_id=task_id, evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="passed", evidence=eev,
            now=104, attestation=att,
        )

    def test_transitive_chain_blocks_queued_and_preserves_history(self):
        self._complete_task("TASK-A", run_base=10)
        s.create_task(self.db, task_id="TASK-B", project_id="demo", kind="engineering",
                      title="B", objective="o", acceptance_criteria=["c"], depends_on=["TASK-A"], now=105)
        s.create_task(self.db, task_id="TASK-C", project_id="demo", kind="engineering",
                      title="C", objective="o", acceptance_criteria=["c"], depends_on=["TASK-B"], now=105)
        # Unrelated project task must stay untouched
        s.create_task(self.db, task_id="OTHER-1", project_id="other-proj", kind="engineering",
                      title="O", objective="o", acceptance_criteria=["c"], now=105)

        with closing(sqlite3.connect(self.db)) as conn:
            evals_before = conn.execute("SELECT COUNT(*) FROM evaluations WHERE task_id='TASK-A'").fetchone()[0]

        rec = s.invalidate_evidence(
            self.db, task_id="TASK-A", reason_code="STALE_RECEIPT",
            evidence_ref="audit://case-1", actor_id="owner-1", now=200,
        )
        self.assertEqual(rec["task_id"], "TASK-A")
        self.assertEqual(rec["attempt"], 1)

        # Idempotent duplicate returns exact existing record
        dup = s.invalidate_evidence(
            self.db, task_id="TASK-A", reason_code="STALE_RECEIPT",
            evidence_ref="audit://case-1", actor_id="owner-1", now=201,
        )
        self.assertEqual(dup, rec)

        task_a = s.get_task(self.db, "TASK-A")
        self.assertEqual(task_a["status"], "completed")
        self.assertEqual(task_a["evidence_invalidations"], [rec])
        self.assertEqual(s.get_task(self.db, "TASK-B")["status"], "blocked")
        self.assertEqual(s.get_task(self.db, "TASK-B")["last_error_code"], "UPSTREAM_EVIDENCE_INVALIDATED")
        self.assertEqual(s.get_task(self.db, "TASK-C")["status"], "blocked")
        self.assertEqual(s.get_task(self.db, "OTHER-1")["status"], "ready")

        with closing(sqlite3.connect(self.db)) as conn:
            evals_after = conn.execute("SELECT COUNT(*) FROM evaluations WHERE task_id='TASK-A'").fetchone()[0]
        self.assertEqual(evals_after, evals_before)

        # New queued task depending on invalidated TASK-A is blocked by _refresh_readiness
        late = s.create_task(self.db, task_id="TASK-LATE", project_id="demo", kind="engineering",
                             title="L", objective="o", acceptance_criteria=["c"], depends_on=["TASK-A"], now=202)
        self.assertEqual(late["status"], "blocked")
        self.assertEqual(late["last_error_code"], "UPSTREAM_EVIDENCE_INVALIDATED")

    def test_awaiting_evaluation_blocks_pass_but_allows_non_pass(self):
        self._complete_task("TASK-A", run_base=20)
        s.create_task(self.db, task_id="TASK-B", project_id="demo", kind="engineering",
                      title="B", objective="o", acceptance_criteria=["c"], depends_on=["TASK-A"], now=105)
        s.claim_next(self.db, builder_id="builder-a", workspace_id="wt-b", now=106)
        bev = reports()
        bev["architecture_review"] = arch_report("builder", "builder-a", "wt-b", "TASK-B", 1, "a" * 40)
        s.submit_for_evaluation(self.db, task_id="TASK-B", builder_id="builder-a", evidence=bev, now=107)
        for offset, role in ((0, "builder"), (1, "evaluator")):
            with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval")):
                s.verify_iteration_ci(self.db, task_id="TASK-B", attempt=1, role=role, run_id=30 + offset, now=108)

        s.invalidate_evidence(
            self.db, task_id="TASK-A", reason_code="REVOKED_SOURCE",
            evidence_ref="audit://case-2", actor_id="owner-1", now=200,
        )
        self.assertEqual(s.get_task(self.db, "TASK-B")["status"], "awaiting_evaluation")
        self.assertEqual(s.task_events(self.db, "TASK-B")[-1]["event_type"], "upstream_evidence_invalidated")

        eev = reports(role="eval")
        eev["architecture_review"] = arch_report("evaluator", "evaluator-a", "wt-e", "TASK-B", 1, "a" * 40)
        att_pass = attest(
            self.priv, "eval-key-1", project_id="demo", task_id="TASK-B", attempt=1,
            candidate_commit="a" * 40, evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="passed", evidence=eev,
        )
        with self.assertRaisesRegex(s.SupervisorError, "upstream evidence invalidated"):
            s.evaluate_task(
                self.db, task_id="TASK-B", evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-e", verdict="passed", evidence=eev,
                now=201, attestation=att_pass,
            )
        self.assertEqual(s.get_task(self.db, "TASK-B")["status"], "awaiting_evaluation")

        # Non-pass verdict is still allowed; changes_requested with invalidated upstream becomes blocked
        with tempfile.TemporaryDirectory() as td2:
            db2 = Path(td2) / "s2.db"
            priv2 = pin_policy(db2, "demo", evaluator_id="evaluator-a")
            s.configure_ci_policy(db2, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))
            s.create_task(db2, task_id="TASK-A2", project_id="demo", kind="engineering",
                          title="A2", objective="o", acceptance_criteria=["c"], now=100)
            s.claim_next(db2, builder_id="builder-a", workspace_id="wt-b", now=101)
            b2 = reports()
            b2["architecture_review"] = arch_report("builder", "builder-a", "wt-b", "TASK-A2", 1, "a" * 40)
            s.submit_for_evaluation(db2, task_id="TASK-A2", builder_id="builder-a", evidence=b2, now=102)
            for off, role in ((0, "builder"), (1, "evaluator")):
                with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval")):
                    s.verify_iteration_ci(db2, task_id="TASK-A2", attempt=1, role=role, run_id=70 + off, now=103)
            e2 = reports(role="eval")
            e2["architecture_review"] = arch_report("evaluator", "evaluator-a", "wt-e", "TASK-A2", 1, "a" * 40)
            att2 = attest(priv2, "eval-key-1", project_id="demo", task_id="TASK-A2", attempt=1,
                          candidate_commit="a" * 40, evaluator_id="evaluator-a",
                          evaluator_workspace_id="wt-e", verdict="passed", evidence=e2)
            s.evaluate_task(db2, task_id="TASK-A2", evaluator_id="evaluator-a",
                            evaluator_workspace_id="wt-e", verdict="passed", evidence=e2, now=104, attestation=att2)
            s.create_task(db2, task_id="TASK-B2", project_id="demo", kind="engineering",
                          title="B2", objective="o", acceptance_criteria=["c"], depends_on=["TASK-A2"],
                          max_attempts=2, now=105)
            s.claim_next(db2, builder_id="builder-a", workspace_id="wt-b", now=106)
            bb2 = reports()
            bb2["architecture_review"] = arch_report("builder", "builder-a", "wt-b", "TASK-B2", 1, "a" * 40)
            s.submit_for_evaluation(db2, task_id="TASK-B2", builder_id="builder-a", evidence=bb2, now=107)
            s.invalidate_evidence(db2, task_id="TASK-A2", reason_code="REVOKED_SOURCE",
                                  evidence_ref="audit://case-b2", actor_id="owner-1", now=108)
            eb2 = reports(role="eval", status="failed")
            att_cr = attest(priv2, "eval-key-1", project_id="demo", task_id="TASK-B2", attempt=1,
                            candidate_commit="a" * 40, evaluator_id="evaluator-a",
                            evaluator_workspace_id="wt-e", verdict="changes_requested", evidence=eb2)
            cr = s.evaluate_task(db2, task_id="TASK-B2", evaluator_id="evaluator-a",
                                 evaluator_workspace_id="wt-e", verdict="changes_requested",
                                 evidence=eb2, now=109, attestation=att_cr)
            self.assertEqual(cr["status"], "blocked")
            self.assertEqual(cr["last_error_code"], "UPSTREAM_EVIDENCE_INVALIDATED")

        att_rej = attest(
            self.priv, "eval-key-1", project_id="demo", task_id="TASK-B", attempt=1,
            candidate_commit="a" * 40, evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="rejected", evidence=eev,
        )
        rej = s.evaluate_task(
            self.db, task_id="TASK-B", evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="rejected", evidence=eev,
            now=202, attestation=att_rej,
        )
        self.assertEqual(rej["status"], "failed")

    def test_completed_downstream_gets_event_only_and_invalid_inputs_refused(self):
        self._complete_task("TASK-A", run_base=40)
        self._complete_task("TASK-B", depends_on=["TASK-A"], run_base=50)
        s.create_task(self.db, task_id="TASK-Q", project_id="demo", kind="engineering",
                      title="Q", objective="o", acceptance_criteria=["c"], now=110)

        s.invalidate_evidence(
            self.db, task_id="TASK-A", reason_code="EXPIRED_CI",
            evidence_ref="audit://case-3", actor_id="owner-1", now=200,
        )
        self.assertEqual(s.get_task(self.db, "TASK-B")["status"], "completed")
        self.assertEqual(s.task_events(self.db, "TASK-B")[-1]["event_type"], "upstream_evidence_invalidated")

        for bad in (
            dict(task_id="X", reason_code="VALID_CODE", evidence_ref="ref", actor_id="owner-1"),
            dict(task_id="UNKNOWN-1", reason_code="VALID_CODE", evidence_ref="ref", actor_id="owner-1"),
            dict(task_id="TASK-Q", reason_code="VALID_CODE", evidence_ref="ref", actor_id="owner-1"),
            dict(task_id="TASK-A", reason_code="bad-code", evidence_ref="ref", actor_id="owner-1"),
            dict(task_id="TASK-A", reason_code="VALID_CODE", evidence_ref="  ", actor_id="owner-1"),
            dict(task_id="TASK-A", reason_code="VALID_CODE", evidence_ref="ref", actor_id="builder"),
            dict(task_id="TASK-A", reason_code="VALID_CODE", evidence_ref="ref", actor_id="supervisor"),
            dict(task_id="TASK-A", reason_code="VALID_CODE", evidence_ref="ref", actor_id="evaluator"),
        ):
            with self.subTest(bad=bad), self.assertRaises(s.SupervisorError):
                s.invalidate_evidence(self.db, **bad)
