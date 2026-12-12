"""Requirements-driven F004 tests using only the public supervisor API.

Reports below are synthetic fixtures for the gate; no external CI is implied.
"""
import base64
import hashlib
import io
import json
import os
import sys
import tempfile
import zipfile
from unittest.mock import patch
from mac_companion.ci_evidence import Policy, verify_run
import unittest
from pathlib import Path

from mac_companion.supervisor import (
    SupervisorError, create_task, claim_next, submit_for_evaluation,
    evaluate_task, get_task, configure_ci_policy, verify_iteration_ci,
)
from tests.governance_fixture import arch_report, attest, pin_policy


def evidence(attempt, role, *, white="passed"):
    records = {}
    for suite, status in (("blackbox", "passed"), ("whitebox", white)):
        records[suite] = {
            "status": status, "run_ref": f"{role}:{attempt}:{suite}",
            "report_sha256": "d" * 64, "passed": int(status == "passed"),
            "failed": int(status == "failed"), "skipped": 0,
        }
    return {"iteration_tests": {"attempt": attempt,
                               "candidate_commit": ("a" if attempt == 1 else "c") * 40,
                               **records}}


def gateway(root):
    """External gh fixture; no supervisor/verifier functions are mocked."""
    repo, pin, commit = "example/factory", "b" * 40, "c" * 40
    prefix = "repos/" + repo
    policy = Policy(repo, 41, pin)
    responses = {prefix + "/contents/.github/workflows/test.yml?ref=" + commit:
                 {"type": "file", "path": ".github/workflows/test.yml", "sha": pin}}
    for run_id in (51, 52):
        run = {"id": run_id, "head_sha": commit, "workflow_id": 41,
               "path": ".github/workflows/test.yml", "event": "push", "status": "completed",
               "conclusion": "success", "run_attempt": 1,
               "repository": {"id": 71, "full_name": repo},
               "head_repository": {"id": 71, "full_name": repo}}
        responses[f"{prefix}/actions/runs/{run_id}"] = run
        jobs, artifacts = [], []
        for index, (suite, name) in enumerate(
                (("blackbox", "blackbox-contract"), ("whitebox", "whitebox-coverage"))):
            job_id = run_id * 10 + index
            report = {"schema_version": "1", "suite": suite, "candidate_commit": commit,
                      "run_id": run_id, "run_attempt": 1, "job": name, "status": "passed",
                      "passed": 5, "failed": 0, "skipped": 0,
                      "coverage_gate": True if suite == "whitebox" else None}
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, "w") as archive:
                archive.writestr(suite + "-evidence.json", json.dumps(report))
            raw = stream.getvalue()
            jobs.append({"id": job_id, "name": name, "head_sha": commit, "run_id": run_id,
                         "run_attempt": 1, "status": "completed", "conclusion": "success",
                         "started_at": "1970-01-01T00:01:49Z"})
            artifacts.append({"id": job_id + 1000, "name": f"iteration-{suite}-1",
                              "expired": False, "size_in_bytes": len(raw),
                              "digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
                              "workflow_run": {"id": run_id, "head_sha": commit,
                                               "repository_id": 71, "head_repository_id": 71}})
            responses[f"{prefix}/actions/artifacts/{job_id+1000}/zip"] = {
                "binary": base64.b64encode(raw).decode()}
        responses[f"{prefix}/actions/runs/{run_id}/attempts/1/jobs?per_page=100"] = {
            "total_count": 2, "jobs": jobs}
        responses[f"{prefix}/actions/runs/{run_id}/artifacts?per_page=100"] = {
            "total_count": 2, "artifacts": artifacts}
    (root / "fixture.json").write_text(json.dumps(responses))
    gh = root / "gh"
    gh.write_text("#!" + sys.executable + "\n" + """
import os, sys, json, base64
from pathlib import Path
if sys.argv[1:6] != ["api","--hostname","github.com","--method","GET"]:
    sys.exit(3)
value = json.loads((Path(os.environ["HOME"]) / "fixture.json").read_text())[sys.argv[6]]
if "binary" in value:
    sys.stdout.buffer.write(base64.b64decode(value["binary"]))
else:
    print(json.dumps(value))
""")
    gh.chmod(0o700)
    return policy, {"HOME": str(root), "PATH": str(root) + os.pathsep + os.environ.get("PATH", "")}


class IterationContractTests(unittest.TestCase):
    def test_each_iteration_tests_then_independent_review_then_next_task(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "state.db"
            for task_id, deps in (("ROUND-001", []), ("ROUND-002", ["ROUND-001"])):
                create_task(db, task_id=task_id, project_id="demo", kind="engineering",
                            title="test", objective="verify", acceptance_criteria=["both pass"],
                            depends_on=deps, now=100)
            def claim(now):
                return claim_next(db, builder_id="builder-a", workspace_id="wt-a", now=now)
            def submit(report, now):
                return submit_for_evaluation(db, task_id="ROUND-001", builder_id="builder-a",
                                             evidence=report, now=now)
            def review(report, verdict, now):
                return evaluate_task(db, task_id="ROUND-001", evaluator_id="reviewer-a",
                                     evaluator_workspace_id="wt-review", evidence=report,
                                     verdict=verdict, now=now)
            self.assertEqual(claim(100)["task_id"], "ROUND-001")
            with self.assertRaises(SupervisorError):
                submit({}, 101)
            submit(evidence(1, "builder", white="failed"), 102)
            with self.assertRaises(SupervisorError):
                review(evidence(1, "review"), "passed", 103)
            self.assertEqual(review(evidence(1, "review", white="failed"),
                                    "changes_requested", 104)["status"], "ready")
            self.assertEqual(get_task(db, "ROUND-002")["status"], "queued")
            self.assertEqual(claim(105)["attempt_count"], 2)
            with self.assertRaises(SupervisorError):
                submit(evidence(1, "builder"), 106)
            policy, env = gateway(Path(directory))
            configure_ci_policy(db, project_id="demo", policy=policy)
            priv = pin_policy(db, "demo", evaluator_id="reviewer-a")
            with patch.dict(os.environ, env):
                builder = verify_run(policy, commit="c" * 40, run_id=51, task_attempt=2)
                builder["architecture_review"] = arch_report(
                    "builder", "builder-a", "wt-a", "ROUND-001", 2, "c" * 40,
                )
                submit(builder, 107)
                reviewer = verify_run(policy, commit="c" * 40, run_id=52, task_attempt=2)
                reviewer["architecture_review"] = arch_report(
                    "evaluator", "reviewer-a", "wt-review", "ROUND-001", 2, "c" * 40,
                )
                def governed_review(report, verdict, now):
                    att = attest(
                        priv, "eval-key-1", project_id="demo", task_id="ROUND-001",
                        attempt=2, candidate_commit="c" * 40, evaluator_id="reviewer-a",
                        evaluator_workspace_id="wt-review", verdict=verdict, evidence=report,
                    )
                    return evaluate_task(db, task_id="ROUND-001", evaluator_id="reviewer-a",
                                         evaluator_workspace_id="wt-review", evidence=report,
                                         verdict=verdict, now=now, attestation=att)
                with self.assertRaises(SupervisorError):
                    governed_review(reviewer, "passed", 110)
                verify_iteration_ci(db, task_id="ROUND-001", attempt=2,
                                    role="builder", run_id=51, now=110)
                with self.assertRaises(SupervisorError):
                    governed_review(reviewer, "passed", 111)
                verify_iteration_ci(db, task_id="ROUND-001", attempt=2,
                                    role="evaluator", run_id=52, now=112)
                self.assertEqual(governed_review(reviewer, "passed", 113)["status"], "completed")
            self.assertEqual(claim(114)["task_id"], "ROUND-002")
