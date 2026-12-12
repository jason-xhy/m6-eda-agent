import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from mac_companion.ci_evidence import Policy
from mac_companion.supervisor import configure_ci_policy, verify_iteration_ci
from tests.governance_fixture import arch_report, attest, pin_policy

from mac_companion.supervisor import (
    SupervisorError, approve_task, cancel_task, claim_next, create_task,
    evaluate_task, get_task, heartbeat, list_tasks, reconcile_interrupted,
    save_checkpoint, submit_for_evaluation, task_events,
)


def fixture_reports(attempt=1, role="builder", status="passed", commit="a" * 40):
    """Synthetic metadata for state-machine tests, not actual test evidence."""
    return {"iteration_tests": {
        "attempt": attempt, "candidate_commit": commit,
        **{suite: {"status": status, "run_ref": f"{role}:{attempt}:{suite}",
                   "report_sha256": "b" * 64, "passed": int(status == "passed"),
                   "failed": int(status == "failed"), "skipped": 0}
           for suite in ("blackbox", "whitebox")}
    }}


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "private" / "supervisor.sqlite3"

    def verify_fixture(self, task_id, attempt=1):
        configure_ci_policy(self.db, project_id="public-demo", policy=Policy("example/factory", 41, "b" * 40))
        for number, role in enumerate(("builder", "evaluator"), 51):
            with patch("mac_companion.supervisor.verify_run", return_value=fixture_reports(attempt, role)):
                verify_iteration_ci(self.db, task_id=task_id, attempt=attempt, role=role, run_id=number)

    def create(self, task_id="EDA-001", **kwargs):
        options = {
            "project_id": "public-demo",
            "kind": "engineering",
            "title": "Read demo design",
            "objective": "Implement a bounded read-only extractor.",
            "acceptance_criteria": ["Extract schematic components", "Preserve source version"],
            "payload": {"scope": "public-synthetic-demo"},
            "required_capabilities": ["eda.doc_api", "eda.invoke"],
        }
        options.update(kwargs)
        return create_task(self.db, task_id=task_id, **options)

    def test_create_task_is_durable_and_payload_is_digest_checked(self):
        task = self.create()
        self.assertEqual(task["status"], "ready")
        self.assertNotIn("payload", get_task(self.db, "EDA-001"))
        self.assertEqual(get_task(self.db, "EDA-001", include_payload=True)["payload"]["scope"],
                         "public-synthetic-demo")
        self.assertEqual(task_events(self.db, "EDA-001")[0]["event_type"], "created")

    def test_priority_order_and_builder_workspace_isolation(self):
        self.create("EDA-LOW", priority=10)
        self.create("EDA-HIGH", priority=90)
        task = claim_next(self.db, builder_id="builder-a", workspace_id="worktree-a", now=100)
        self.assertEqual(task["task_id"], "EDA-HIGH")
        self.assertEqual(task["workspace_id"], "worktree-a")
        self.assertEqual(task["status"], "running")
        self.assertEqual(claim_next(self.db, builder_id="builder-b",
                                    workspace_id="worktree-b", now=100)["task_id"], "EDA-LOW")

    def test_dependencies_hold_task_until_prerequisite_completes(self):
        self.create("EDA-BASE")
        dependent = self.create("EDA-NEXT", depends_on=["EDA-BASE"])
        self.assertEqual(dependent["status"], "queued")
        base = claim_next(self.db, builder_id="builder", workspace_id="wt")
        self.assertEqual(base["task_id"], "EDA-BASE")
        checkpoint_time = base["lease_until"] - 1
        save_checkpoint(self.db, task_id="EDA-BASE", builder_id="builder",
                        checkpoint={"phase": "done"}, now=checkpoint_time)
        builder_ev = fixture_reports()
        builder_ev["architecture_review"] = arch_report(
            "builder", "builder", "wt", "EDA-BASE", 1, "a" * 40,
        )
        submit_for_evaluation(self.db, task_id="EDA-BASE", builder_id="builder",
                              evidence=builder_ev, now=checkpoint_time)
        self.verify_fixture("EDA-BASE")
        priv = pin_policy(self.db, "public-demo", evaluator_id="evaluator")
        eval_ev = fixture_reports(role="evaluator")
        eval_ev["architecture_review"] = arch_report(
            "evaluator", "evaluator", "eval-wt", "EDA-BASE", 1, "a" * 40,
        )
        att = attest(
            priv, "eval-key-1", project_id="public-demo", task_id="EDA-BASE",
            attempt=1, candidate_commit="a" * 40, evaluator_id="evaluator",
            evaluator_workspace_id="eval-wt", verdict="passed", evidence=eval_ev,
        )
        evaluate_task(self.db, task_id="EDA-BASE", evaluator_id="evaluator",
                      evaluator_workspace_id="eval-wt", verdict="passed",
                      evidence=eval_ev, now=checkpoint_time, attestation=att)
        self.assertEqual(get_task(self.db, "EDA-NEXT")["status"], "ready")

    def test_approval_gate_and_non_self_approval(self):
        task = self.create("EDA-APPROVAL", requires_approval=True)
        self.assertEqual(task["status"], "waiting_approval")
        self.assertIsNone(claim_next(self.db, builder_id="builder", workspace_id="wt"))
        with self.assertRaisesRegex(SupervisorError, "human or external"):
            approve_task(self.db, task_id="EDA-APPROVAL", approver_id="builder")
        approved = approve_task(self.db, task_id="EDA-APPROVAL", approver_id="human-approver")
        self.assertEqual(approved["status"], "ready")

    def test_checkpoint_and_heartbeat_require_current_lease_owner(self):
        self.create()
        task = claim_next(self.db, builder_id="builder-a", workspace_id="wt-a", now=100,
                          lease_seconds=30)
        self.assertEqual(save_checkpoint(
            self.db, task_id=task["task_id"], builder_id="builder-a",
            checkpoint={"step": 2}, now=110
        ), get_task(self.db, task["task_id"])["checkpoint_sha256"])
        self.assertEqual(heartbeat(self.db, task_id=task["task_id"], builder_id="builder-a",
                                   now=115, lease_seconds=60), 175)
        with self.assertRaisesRegex(SupervisorError, "not owned"):
            save_checkpoint(self.db, task_id=task["task_id"], builder_id="builder-b",
                            checkpoint={}, now=120)

    def test_expired_lease_becomes_interrupted_not_auto_replayed(self):
        self.create()
        task = claim_next(self.db, builder_id="builder", workspace_id="wt", now=100,
                          lease_seconds=30)
        self.assertIsNone(claim_next(self.db, builder_id="builder-2", workspace_id="wt-2", now=130))
        self.assertEqual(get_task(self.db, task["task_id"])["status"], "interrupted")
        self.assertEqual(task_events(self.db, task["task_id"])[-1]["event_type"], "lease_expired")
        resumed = reconcile_interrupted(self.db, task_id=task["task_id"],
                                         decision="resume", actor_id="human-approver", now=131)
        self.assertEqual(resumed["status"], "ready")
        claimed = claim_next(self.db, builder_id="builder-2", workspace_id="wt-2", now=132)
        self.assertEqual(claimed["task_id"], task["task_id"])
        self.assertEqual(claimed["attempt_count"], 2)

    def test_evaluator_must_be_independent_and_pass_is_required_for_completion(self):
        self.create()
        task = claim_next(self.db, builder_id="builder", workspace_id="wt-builder")
        builder_ev = fixture_reports()
        builder_ev["architecture_review"] = arch_report(
            "builder", "builder", "wt-builder", task["task_id"], 1, "a" * 40,
        )
        submit_for_evaluation(self.db, task_id=task["task_id"], builder_id="builder",
                              evidence=builder_ev)
        with self.assertRaisesRegex(SupervisorError, "independent"):
            evaluate_task(self.db, task_id=task["task_id"], evaluator_id="builder",
                          evaluator_workspace_id="wt-eval", verdict="passed", evidence={})
        with self.assertRaisesRegex(SupervisorError, "independent"):
            evaluate_task(self.db, task_id=task["task_id"], evaluator_id="evaluator",
                          evaluator_workspace_id="wt-builder", verdict="passed", evidence={})
        self.verify_fixture(task["task_id"])
        priv = pin_policy(self.db, "public-demo", evaluator_id="evaluator")
        eval_ev = fixture_reports(role="evaluator")
        eval_ev["architecture_review"] = arch_report(
            "evaluator", "evaluator", "wt-eval", task["task_id"], 1, "a" * 40,
        )
        att = attest(
            priv, "eval-key-1", project_id="public-demo", task_id=task["task_id"],
            attempt=1, candidate_commit="a" * 40, evaluator_id="evaluator",
            evaluator_workspace_id="wt-eval", verdict="passed", evidence=eval_ev,
        )
        done = evaluate_task(self.db, task_id=task["task_id"], evaluator_id="evaluator",
                             evaluator_workspace_id="wt-eval", verdict="passed",
                             evidence=eval_ev, attestation=att)
        self.assertEqual(done["status"], "completed")

    def test_changes_requested_requeues_until_attempt_limit(self):
        self.create("EDA-RETRY", max_attempts=2)
        task = claim_next(self.db, builder_id="builder", workspace_id="wt")
        submit_for_evaluation(self.db, task_id=task["task_id"], builder_id="builder",
                              evidence=fixture_reports(status="failed"))
        changed = evaluate_task(self.db, task_id=task["task_id"], evaluator_id="evaluator",
                                evaluator_workspace_id="eval-wt", verdict="changes_requested",
                                evidence=fixture_reports(role="evaluator", status="failed"))
        self.assertEqual(changed["status"], "ready")
        task = claim_next(self.db, builder_id="builder-2", workspace_id="wt-2")
        submit_for_evaluation(self.db, task_id=task["task_id"], builder_id="builder-2",
                              evidence=fixture_reports(attempt=2, status="failed"))
        failed = evaluate_task(self.db, task_id=task["task_id"], evaluator_id="evaluator-2",
                               evaluator_workspace_id="eval-wt-2", verdict="changes_requested",
                               evidence=fixture_reports(attempt=2, role="evaluator", status="failed"))
        self.assertEqual(failed["status"], "failed")

    def test_dependency_failure_blocks_dependents(self):
        self.create("EDA-BASE")
        self.create("EDA-NEXT", depends_on=["EDA-BASE"])
        base = claim_next(self.db, builder_id="builder", workspace_id="wt")
        submit_for_evaluation(self.db, task_id=base["task_id"], builder_id="builder", evidence=fixture_reports())
        rejected = evaluate_task(self.db, task_id=base["task_id"], evaluator_id="evaluator",
                                 evaluator_workspace_id="eval-wt", verdict="rejected", evidence=fixture_reports(role="evaluator"))
        self.assertEqual(rejected["status"], "failed")
        self.assertEqual(get_task(self.db, "EDA-NEXT")["status"], "blocked")

    def test_cancel_only_before_active_execution(self):
        self.create("EDA-CANCEL")
        cancelled = cancel_task(self.db, task_id="EDA-CANCEL", actor_id="human")
        self.assertEqual(cancelled["status"], "cancelled")
        self.create("EDA-ACTIVE")
        task = claim_next(self.db, builder_id="builder", workspace_id="wt")
        with self.assertRaisesRegex(SupervisorError, "cannot be cancelled"):
            cancel_task(self.db, task_id=task["task_id"], actor_id="human")

    def test_reject_invalid_specs_dependencies_and_bounds(self):
        with self.assertRaisesRegex(SupervisorError, "unsupported task kind"):
            self.create("BAD-KIND", kind="arbitrary-shell")
        with self.assertRaisesRegex(SupervisorError, "JSON-compatible"):
            self.create("BAD-PAYLOAD", payload={"code": object()})
        with self.assertRaisesRegex(SupervisorError, "does not exist"):
            self.create("BAD-DEP", depends_on=["MISSING"])
        with self.assertRaisesRegex(SupervisorError, "duplicate capability"):
            self.create("BAD-CAP", required_capabilities=["eda.invoke", "eda.invoke"])

    def test_state_directory_permissions_are_enforced(self):
        shared = Path(self.tmp.name) / "shared"
        shared.mkdir(mode=0o755)
        os.chmod(shared, 0o755)
        with self.assertRaisesRegex(SupervisorError, "private"):
            create_task(shared / "supervisor.sqlite3", task_id="EDA-SHARED",
                        project_id="public-demo", kind="research", title="t", objective="o",
                        acceptance_criteria=["a"])

    def test_event_tampering_is_detected(self):
        self.create("EDA-AUDIT")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE events SET details_json='{}' WHERE task_id='EDA-AUDIT'")
        with self.assertRaisesRegex(SupervisorError, "integrity"):
            task_events(self.db, "EDA-AUDIT")

    def test_task_listing_is_project_scoped(self):
        self.create("EDA-ONE")
        create_task(self.db, task_id="SW-ONE", project_id="software-demo",
                    kind="engineering", title="software", objective="build",
                    acceptance_criteria=["tests"])
        self.assertEqual([x["task_id"] for x in list_tasks(self.db, project_id="public-demo")],
                         ["EDA-ONE"])

    def test_expired_task_at_attempt_limit_cannot_be_resumed(self):
        self.create("EDA-EXHAUSTED", max_attempts=1)
        task = claim_next(self.db, builder_id="builder", workspace_id="wt",
                          now=100, lease_seconds=30)
        self.assertIsNone(claim_next(self.db, builder_id="builder-2",
                                     workspace_id="wt-2", now=130))
        with self.assertRaisesRegex(SupervisorError, "attempt limit"):
            reconcile_interrupted(self.db, task_id=task["task_id"],
                                  decision="resume", actor_id="human-approver", now=131)

    def test_invalid_actor_types_fail_with_domain_error(self):
        self.create("EDA-ACTOR")
        with self.assertRaisesRegex(SupervisorError, "builder or workspace"):
            claim_next(self.db, builder_id=None, workspace_id="wt")
        with self.assertRaisesRegex(SupervisorError, "approver"):
            approve_task(self.db, task_id="EDA-ACTOR", approver_id=None)
