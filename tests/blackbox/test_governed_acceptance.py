"""Blackbox end-to-end test for governed F003 acceptance with F005 reviews and CLI attestation."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mac_companion import supervisor as s
from mac_companion.ci_evidence import Policy
from tests.governance_fixture import RULES_SHA256, arch_report
from tests.test_mac_companion_iteration_gate import reports


class GovernedAcceptanceBlackboxTests(unittest.TestCase):
    def test_end_to_end_cli_attestation_and_self_signed_rejection(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "supervisor.sqlite3"
            eval_priv = root / "evaluator.key"
            builder_priv = root / "builder.key"

            kg_eval = subprocess.run(
                [sys.executable, "-m", "mac_companion.evaluator_attestation",
                 "keygen", "--private-out", str(eval_priv)],
                capture_output=True, text=True, check=True,
            )
            eval_pub_hex = json.loads(kg_eval.stdout)["public_key"]

            subprocess.run(
                [sys.executable, "-m", "mac_companion.evaluator_attestation",
                 "keygen", "--private-out", str(builder_priv)],
                capture_output=True, text=True, check=True,
            )

            s.create_task(
                db, task_id="TASK-A", project_id="demo", kind="engineering",
                title="core task", objective="complete with governed acceptance",
                acceptance_criteria=["f004", "f005", "attestation"],
                requires_approval=True, now=100,
            )
            s.create_task(
                db, task_id="TASK-B", project_id="demo", kind="engineering",
                title="dependent task", objective="unlock only on TASK-A completion",
                acceptance_criteria=["ready"], depends_on=["TASK-A"], now=100,
            )
            s.configure_ci_policy(db, project_id="demo", policy=Policy("example/factory", 41, "b" * 40))
            s.configure_governance_policy(
                db, project_id="demo", rules_sha256=RULES_SHA256,
                evaluators={"eval-key-1": ("evaluator-a", eval_pub_hex)},
            )

            s.approve_task(db, task_id="TASK-A", approver_id="owner", now=101)
            s.claim_next(db, builder_id="builder-a", workspace_id="wt-builder", now=102)

            builder_ev = reports()
            builder_ev["architecture_review"] = arch_report(
                "builder", "builder-a", "wt-builder", "TASK-A", 1, "a" * 40,
            )
            s.submit_for_evaluation(db, task_id="TASK-A", builder_id="builder-a",
                                    evidence=builder_ev, now=103)

            for run_id, role in ((501, "builder"), (502, "evaluator")):
                with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval")):
                    s.verify_iteration_ci(db, task_id="TASK-A", attempt=1, role=role, run_id=run_id, now=104)

            eval_ev = reports(role="eval")
            eval_ev["architecture_review"] = arch_report(
                "evaluator", "evaluator-a", "wt-eval", "TASK-A", 1, "a" * 40,
            )
            ev_file = root / "eval_evidence.json"
            ev_file.write_text(json.dumps(eval_ev), encoding="utf-8")

            stmt_proc = subprocess.run(
                [sys.executable, "-m", "mac_companion.evaluator_attestation",
                 "statement", "--project-id", "demo", "--task-id", "TASK-A", "--attempt", "1",
                 "--candidate-commit", "a" * 40, "--evaluator-id", "evaluator-a",
                 "--evaluator-workspace-id", "wt-eval", "--verdict", "passed",
                 "--evidence-file", str(ev_file), "--rules-sha256", RULES_SHA256],
                capture_output=True, check=True,
            )
            stmt_file = root / "statement.bin"
            stmt_file.write_bytes(stmt_proc.stdout)

            # Negative: Builder signs with its own unpinned key -> rejected, TASK-A stays awaiting_evaluation, TASK-B stays queued
            builder_sig = subprocess.run(
                [sys.executable, "-m", "mac_companion.evaluator_attestation",
                 "sign", "--private", str(builder_priv), "--statement-file", str(stmt_file)],
                capture_output=True, text=True, check=True,
            ).stdout.strip()
            with self.assertRaisesRegex(s.SupervisorError, "not pinned"):
                s.evaluate_task(
                    db, task_id="TASK-A", evaluator_id="evaluator-a",
                    evaluator_workspace_id="wt-eval", verdict="passed",
                    evidence=eval_ev, now=105,
                    attestation={"key_id": "builder-key", "signature": builder_sig},
                )
            self.assertEqual(s.get_task(db, "TASK-A")["status"], "awaiting_evaluation")
            self.assertEqual(s.get_task(db, "TASK-B")["status"], "queued")

            # Positive: Evaluator signs with pinned key -> TASK-A completed, TASK-B ready
            eval_sig = subprocess.run(
                [sys.executable, "-m", "mac_companion.evaluator_attestation",
                 "sign", "--private", str(eval_priv), "--statement-file", str(stmt_file)],
                capture_output=True, text=True, check=True,
            ).stdout.strip()
            done = s.evaluate_task(
                db, task_id="TASK-A", evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-eval", verdict="passed",
                evidence=eval_ev, now=106,
                attestation={"key_id": "eval-key-1", "signature": eval_sig},
            )
            self.assertEqual(done["status"], "completed")
            self.assertEqual(s.get_task(db, "TASK-B")["status"], "ready")
