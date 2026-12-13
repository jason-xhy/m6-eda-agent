"""Whitebox tests for Evaluator key revocation and rotation."""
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


class KeyRevocationAndRotationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "state.db"
        self.priv1, self.pub1 = generate_keypair()
        self.priv2, self.pub2 = generate_keypair()
        s.configure_governance_policy(
            self.db,
            project_id="demo",
            rules_sha256=RULES_SHA256,
            evaluators={
                "key-1": ("evaluator-a", self.pub1.hex()),
                "key-other": ("evaluator-b", self.pub2.hex()),
            },
        )
        s.configure_ci_policy(self.db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))

    def _submit_and_ci(self, task_id: str, run_base: int, *, depends_on: list[str] | None = None):
        s.create_task(
            self.db, task_id=task_id, project_id="demo", kind="engineering",
            title=task_id, objective="obj", acceptance_criteria=["ok"],
            depends_on=depends_on, now=100,
        )
        s.claim_next(self.db, builder_id="builder-a", workspace_id="wt-b", now=101)
        bev = reports()
        bev["architecture_review"] = arch_report("builder", "builder-a", "wt-b", task_id, 1, "a" * 40)
        s.submit_for_evaluation(self.db, task_id=task_id, builder_id="builder-a", evidence=bev, now=102)
        for off, role in ((0, "builder"), (1, "evaluator")):
            with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval")):
                s.verify_iteration_ci(self.db, task_id=task_id, attempt=1, role=role,
                                      run_id=run_base + off, now=103)

    def _eval(self, task_id: str, priv: bytes, key_id: str, evaluator_id: str,
              verdict: str = "passed", now: int = 104):
        eev = reports(role="eval", status="passed" if verdict == "passed" else "failed")
        if verdict == "passed":
            eev["architecture_review"] = arch_report("evaluator", evaluator_id, "wt-e", task_id, 1, "a" * 40)
        att = attest(
            priv, key_id, project_id="demo", task_id=task_id, attempt=1,
            candidate_commit="a" * 40, evaluator_id=evaluator_id,
            evaluator_workspace_id="wt-e", verdict=verdict, evidence=eev,
        )
        return s.evaluate_task(
            self.db, task_id=task_id, evaluator_id=evaluator_id,
            evaluator_workspace_id="wt-e", verdict=verdict, evidence=eev,
            now=now, attestation=att,
        )

    def test_revoked_key_refused_for_pass_and_non_pass_and_rotated_key_works(self):
        self._submit_and_ci("REV-1", 10)
        res = s.revoke_evaluator_key(
            self.db, project_id="demo", key_id="key-1",
            reason_code="KEY_COMPROMISED", actor_id="owner-1",
            invalidate_signed_completions=False, now=105,
        )
        self.assertEqual(res["invalidated_task_ids"], [])

        for verdict in ("passed", "rejected", "changes_requested"):
            with self.subTest(verdict=verdict), self.assertRaisesRegex(s.SupervisorError, "attestation key revoked"):
                self._eval("REV-1", self.priv1, "key-1", "evaluator-a", verdict=verdict)
        self.assertEqual(s.get_task(self.db, "REV-1")["status"], "awaiting_evaluation")

        priv3, pub3 = generate_keypair()
        rot = s.rotate_evaluator_key(
            self.db, project_id="demo", new_key_id="key-3",
            evaluator_id="evaluator-a", public_key=pub3.hex(),
            actor_id="owner-1", now=106,
        )
        self.assertEqual(rot["key_id"], "key-3")
        done = self._eval("REV-1", priv3, "key-3", "evaluator-a", verdict="passed", now=107)
        self.assertEqual(done["status"], "completed")

    def test_rotate_validation_and_limits(self):
        _, pub = generate_keypair()
        with self.assertRaisesRegex(s.SupervisorError, "already exists"):
            s.rotate_evaluator_key(
                self.db, project_id="demo", new_key_id="key-1",
                evaluator_id="evaluator-a", public_key=pub.hex(), actor_id="owner-1",
            )
        with self.assertRaisesRegex(s.SupervisorError, "public key"):
            s.rotate_evaluator_key(
                self.db, project_id="demo", new_key_id="key-bad",
                evaluator_id="evaluator-a", public_key="bad", actor_id="owner-1",
            )
        with self.assertRaisesRegex(s.SupervisorError, "not configured"):
            s.rotate_evaluator_key(
                self.db, project_id="other-proj", new_key_id="key-x",
                evaluator_id="evaluator-a", public_key=pub.hex(), actor_id="owner-1",
            )
        # Duplicate public key in initial configure_governance_policy rejected
        with self.assertRaisesRegex(s.SupervisorError, "duplicate evaluator public key"):
            s.configure_governance_policy(
                self.db, project_id="dup-proj", rules_sha256=RULES_SHA256,
                evaluators={"k1": ("eval-1", self.pub1.hex()), "k2": ("eval-2", self.pub1.hex())},
            )
        # Reusing active or revoked public_key in rotate_evaluator_key rejected
        with self.assertRaisesRegex(s.SupervisorError, "already registered or revoked"):
            s.rotate_evaluator_key(
                self.db, project_id="demo", new_key_id="key-1-reborn",
                evaluator_id="evaluator-a", public_key=self.pub1.hex(), actor_id="owner-1",
            )
        # Active limit is 10 (currently 2 active: key-1, key-other). Add 8 more -> 10, 9th fails.
        for i in range(8):
            _, p = generate_keypair()
            s.rotate_evaluator_key(
                self.db, project_id="demo", new_key_id=f"extra-{i}",
                evaluator_id="evaluator-a", public_key=p.hex(), actor_id="owner-1",
            )
        with self.assertRaisesRegex(s.SupervisorError, "maximum active"):
            s.rotate_evaluator_key(
                self.db, project_id="demo", new_key_id="extra-overflow",
                evaluator_id="evaluator-a", public_key=pub.hex(), actor_id="owner-1",
            )

    def test_revoke_idempotency_and_validation_and_selective_invalidation(self):
        self._submit_and_ci("TASK-A", 20)
        self._eval("TASK-A", self.priv1, "key-1", "evaluator-a", verdict="passed")
        self._submit_and_ci("TASK-B", 30)
        self._eval("TASK-B", self.priv2, "key-other", "evaluator-b", verdict="passed")
        s.create_task(self.db, task_id="TASK-DEP", project_id="demo", kind="engineering",
                      title="dep", objective="o", acceptance_criteria=["c"],
                      depends_on=["TASK-A"], now=105)

        out = s.revoke_evaluator_key(
            self.db, project_id="demo", key_id="key-1",
            reason_code="KEY_LEAK", actor_id="owner-1",
            invalidate_signed_completions=True, now=200,
        )
        self.assertEqual(out["invalidated_task_ids"], ["TASK-A"])
        self.assertEqual(len(s.get_task(self.db, "TASK-A")["evidence_invalidations"]), 1)
        self.assertEqual(s.get_task(self.db, "TASK-B")["evidence_invalidations"], [])
        self.assertEqual(s.get_task(self.db, "TASK-DEP")["status"], "blocked")
        self.assertEqual(s.get_task(self.db, "TASK-DEP")["last_error_code"], "UPSTREAM_EVIDENCE_INVALIDATED")

        # Idempotent same reason
        dup = s.revoke_evaluator_key(
            self.db, project_id="demo", key_id="key-1",
            reason_code="KEY_LEAK", actor_id="owner-1",
            invalidate_signed_completions=True, now=201,
        )
        self.assertEqual(dup["reason_code"], "KEY_LEAK")

        # Different reason raises
        with self.assertRaisesRegex(s.SupervisorError, "already revoked"):
            s.revoke_evaluator_key(
                self.db, project_id="demo", key_id="key-1",
                reason_code="OTHER_REASON", actor_id="owner-1",
                invalidate_signed_completions=False,
            )

        for bad in (
            dict(project_id="demo", key_id="unknown-k", reason_code="KEY_LEAK", actor_id="owner-1", invalidate_signed_completions=False),
            dict(project_id="demo", key_id="key-other", reason_code="KEY_LEAK", actor_id="builder", invalidate_signed_completions=False),
            dict(project_id="demo", key_id="key-other", reason_code="KEY_LEAK", actor_id="owner-1", invalidate_signed_completions="yes"),
            dict(project_id="demo", key_id="key-other", reason_code="bad\n", actor_id="owner-1", invalidate_signed_completions=False),
        ):
            with self.subTest(bad=bad), self.assertRaises(s.SupervisorError):
                s.revoke_evaluator_key(self.db, **bad)

    def test_revocation_matches_final_attempt_only_and_allows_escalation_to_invalidate(self):
        # Task with attempt 1 (changes_requested by key-1) and attempt 2 (passed by key-other)
        s.create_task(
            self.db, task_id="MULTI-1", project_id="demo", kind="engineering",
            title="multi", objective="o", acceptance_criteria=["ok"], max_attempts=2, now=100,
        )
        s.claim_next(self.db, builder_id="builder-a", workspace_id="wt-b", now=101)
        b1 = reports(attempt=1, status="failed")
        s.submit_for_evaluation(self.db, task_id="MULTI-1", builder_id="builder-a", evidence=b1, now=102)
        e1 = reports(attempt=1, role="eval", status="failed")
        att1 = attest(
            self.priv1, "key-1", project_id="demo", task_id="MULTI-1", attempt=1,
            candidate_commit="a" * 40, evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="changes_requested", evidence=e1,
        )
        s.evaluate_task(
            self.db, task_id="MULTI-1", evaluator_id="evaluator-a",
            evaluator_workspace_id="wt-e", verdict="changes_requested",
            evidence=e1, now=103, attestation=att1,
        )

        # Attempt 2 completed by key-other
        s.claim_next(self.db, builder_id="builder-a", workspace_id="wt-b", now=104)
        b2 = reports(attempt=2)
        b2["architecture_review"] = arch_report("builder", "builder-a", "wt-b", "MULTI-1", 2, "a" * 40)
        s.submit_for_evaluation(self.db, task_id="MULTI-1", builder_id="builder-a", evidence=b2, now=105)
        for off, role in ((0, "builder"), (1, "evaluator")):
            with patch.object(s, "verify_run", return_value=reports(attempt=2, role="builder" if role == "builder" else "eval")):
                s.verify_iteration_ci(self.db, task_id="MULTI-1", attempt=2, role=role, run_id=90 + off, now=106)
        e2 = reports(attempt=2, role="eval")
        e2["architecture_review"] = arch_report("evaluator", "evaluator-b", "wt-e", "MULTI-1", 2, "a" * 40)
        att2 = attest(
            self.priv2, "key-other", project_id="demo", task_id="MULTI-1", attempt=2,
            candidate_commit="a" * 40, evaluator_id="evaluator-b",
            evaluator_workspace_id="wt-e", verdict="passed", evidence=e2,
        )
        self.assertEqual(
            s.evaluate_task(
                self.db, task_id="MULTI-1", evaluator_id="evaluator-b",
                evaluator_workspace_id="wt-e", verdict="passed",
                evidence=e2, now=107, attestation=att2,
            )["status"],
            "completed",
        )

        # Revoking key-1 with invalidate_signed_completions=True must NOT invalidate MULTI-1
        out1 = s.revoke_evaluator_key(
            self.db, project_id="demo", key_id="key-1",
            reason_code="KEY_LEAK", actor_id="owner-1",
            invalidate_signed_completions=True, now=108,
        )
        self.assertEqual(out1["invalidated_task_ids"], [])
        self.assertEqual(s.get_task(self.db, "MULTI-1")["evidence_invalidations"], [])

        # Escalating key-other from False -> True with same reason invalidates MULTI-1
        out2 = s.revoke_evaluator_key(
            self.db, project_id="demo", key_id="key-other",
            reason_code="KEY_LEAK", actor_id="owner-1",
            invalidate_signed_completions=False, now=109,
        )
        self.assertEqual(out2["invalidated_task_ids"], [])
        out3 = s.revoke_evaluator_key(
            self.db, project_id="demo", key_id="key-other",
            reason_code="KEY_LEAK", actor_id="owner-1",
            invalidate_signed_completions=True, now=110,
        )
        self.assertEqual(out3["invalidated_task_ids"], ["MULTI-1"])
        self.assertEqual(len(s.get_task(self.db, "MULTI-1")["evidence_invalidations"]), 1)
        with self.assertRaisesRegex(s.SupervisorError, "already registered or revoked"):
            s.rotate_evaluator_key(
                self.db, project_id="demo", new_key_id="key-other-reborn",
                evaluator_id="evaluator-b", public_key=self.pub2.hex(), actor_id="owner-1",
            )
