import hashlib
import io
import json
import unittest
import zipfile
import subprocess
from unittest.mock import patch, Mock
from copy import deepcopy

from mac_companion import ci_evidence as module
from mac_companion.ci_evidence import (
    EvidenceError, Policy, verify_report, verify_run, WORKFLOW_PATH, JOBS,
)

REPO = "example/factory"
COMMIT = "a" * 40
BLOB = "b" * 40
POLICY = Policy(REPO, 41, BLOB)
RUN = {"id": 51, "head_sha": COMMIT, "workflow_id": 41, "path": WORKFLOW_PATH,
       "event": "push", "status": "completed", "conclusion": "success", "run_attempt": 2,
       "repository": {"full_name": REPO, "id": 71},
       "head_repository": {"full_name": REPO, "id": 71}}
WORKFLOW = {"path": WORKFLOW_PATH, "type": "file", "sha": BLOB}


def fixture(suite="whitebox", **changes):
    report = {"schema_version": "1", "suite": suite, "candidate_commit": COMMIT,
              "run_id": 51, "run_attempt": 2, "job": JOBS[suite], "status": "passed",
              "passed": 3, "failed": 0, "skipped": 1,
              "coverage_gate": True if suite == "whitebox" else None}
    report.update(changes)
    raw = json.dumps(report).encode()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr(f"{suite}-evidence.json", raw)
    data = stream.getvalue()
    number = 61 if suite == "whitebox" else 62
    job = {"id": number, "name": JOBS[suite], "head_sha": COMMIT, "run_id": 51,
           "run_attempt": 2, "status": "completed", "conclusion": "success"}
    artifact = {"id": number + 100, "name": f"iteration-{suite}-2", "expired": False,
                "size_in_bytes": len(data), "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
                "workflow_run": {"id": 51, "head_sha": COMMIT,
                                 "repository_id": 71, "head_repository_id": 71}}
    return {"commit": COMMIT, "run_id": 51, "suite": suite, "run": deepcopy(RUN),
            "workflow": deepcopy(WORKFLOW), "job": job, "artifact": artifact,
            "archive": data}, raw


class EvidenceVerifierTests(unittest.TestCase):
    def test_report_hash_and_actual_counts(self):
        f, raw = fixture()
        receipt = verify_report(POLICY, **f)
        self.assertEqual(receipt["report_sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(receipt["run_ref"], "github:61:2")
        self.assertEqual(receipt["passed"], 3)
        self.assertEqual(receipt["skipped"], 1)

    def test_wrong_candidate_workflow_job_or_artifact_denied(self):
        changes = [("run", "head_sha", "c" * 40), ("run", "conclusion", "failure"),
                   ("workflow", "sha", "c" * 40), ("job", "run_attempt", 1),
                   ("job", "conclusion", "skipped"), ("artifact", "expired", True),
                   ("artifact", "name", "iteration-whitebox-1"),
                   ("artifact", "digest", "sha256:" + "0" * 64)]
        for key, field, value in changes:
            f, _ = fixture()
            f[key][field] = value
            with self.subTest(key=key, field=field), self.assertRaises(EvidenceError):
                verify_report(POLICY, **f)

    def test_rejects_nonpassing_or_forged_report_identity(self):
        for change in ({"candidate_commit": "c" * 40}, {"run_id": 52},
                       {"run_attempt": 1}, {"coverage_gate": False},
                       {"passed": 0}, {"failed": 1}, {"passed": True},
                       {"status": "blocked"}, {"extra": "untrusted"}):
            f, _ = fixture(**change)
            with self.subTest(change=change), self.assertRaises(EvidenceError):
                verify_report(POLICY, **f)

    def test_rejects_zip_path_or_extra_file_even_with_matching_digest(self):
        for entries in ([("../whitebox-evidence.json", "{}")],
                        [("whitebox-evidence.json", "{}"), ("extra", "{}")]):
            f, _ = fixture()
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, "w") as archive:
                for name, data in entries:
                    archive.writestr(name, data)
            f["archive"] = stream.getvalue()
            f["artifact"]["size_in_bytes"] = len(f["archive"])
            f["artifact"]["digest"] = "sha256:" + hashlib.sha256(f["archive"]).hexdigest()
            with self.assertRaises(EvidenceError):
                verify_report(POLICY, **f)

    def test_fetches_both_distinct_reports_and_fails_on_truncation(self):
        first, _ = fixture("blackbox")
        second, _ = fixture()
        prefix = f"repos/{REPO}"
        responses = {
            f"{prefix}/actions/runs/51": RUN,
            f"{prefix}/contents/{WORKFLOW_PATH}?ref={COMMIT}": WORKFLOW,
            f"{prefix}/actions/runs/51/attempts/2/jobs?per_page=100":
                {"total_count": 2, "jobs": [first["job"], second["job"]]},
            f"{prefix}/actions/runs/51/artifacts?per_page=100":
                {"total_count": 2, "artifacts": [first["artifact"], second["artifact"]]},
            f"{prefix}/actions/artifacts/161/zip": second["archive"],
            f"{prefix}/actions/artifacts/162/zip": first["archive"],
        }
        def get(endpoint, *, binary=False):
            return responses[endpoint]
        result = verify_run(POLICY, commit=COMMIT, run_id=51, task_attempt=3, get=get)
        self.assertEqual(result["iteration_tests"]["attempt"], 3)
        self.assertNotEqual(result["iteration_tests"]["blackbox"]["run_ref"],
                            result["iteration_tests"]["whitebox"]["run_ref"])
        responses[f"{prefix}/actions/runs/51/artifacts?per_page=100"]["total_count"] = 101
        with self.assertRaises(EvidenceError):
            verify_run(POLICY, commit=COMMIT, run_id=51, task_attempt=3, get=get)


    def test_policy_and_unknown_suite_validation(self):
        for repository, workflow_id, blob in (("../repo", 41, BLOB), ("example/..", 41, BLOB),
                                                ("bad", 41, BLOB), (REPO, True, BLOB),
                                                (REPO, 41, "main")):
            with self.subTest(repository=repository), self.assertRaises(EvidenceError):
                Policy(repository, workflow_id, blob)
        f, _ = fixture()
        f["suite"] = []
        with self.assertRaises(EvidenceError):
            verify_report(POLICY, **f)

    def test_read_only_gh_wrapper_json_binary_errors_and_minimal_environment(self):
        with patch.object(module.shutil, "which", return_value="/usr/bin/gh"), \
             patch.object(module.subprocess, "run") as execute, \
             patch.dict(module.os.environ, {"PATH": "/usr/bin", "HOME": "/home/test",
                                            "OPENAI_API_KEY": "not forwarded"}, clear=True):
            execute.return_value = Mock(returncode=0, stdout=b'{"id":1}')
            self.assertEqual(module._gh("repos/example/factory"), {"id": 1})
            self.assertEqual(module._gh("repos/example/factory", binary=True), b'{"id":1}')
            args, kwargs = execute.call_args
            self.assertEqual(args[0][:6], ["/usr/bin/gh", "api", "--hostname",
                                          "github.com", "--method", "GET"])
            self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
            self.assertEqual(kwargs["timeout"], 30)
            for response in (Mock(returncode=1, stdout=b"error"),
                             Mock(returncode=0, stdout=b""), Mock(returncode=0, stdout=b"invalid")):
                execute.return_value = response
                with self.assertRaises(EvidenceError):
                    module._gh("repos/example/factory")
            execute.side_effect = subprocess.TimeoutExpired("gh", 30)
            with self.assertRaises(EvidenceError):
                module._gh("repos/example/factory")
        with patch.object(module.shutil, "which", return_value=None):
            with self.assertRaises(EvidenceError):
                module._gh("repos/example/factory")

    def test_cli_reports_success_and_failure_without_exception_text(self):
        args = ["ci_evidence", "--repository", REPO, "--workflow-id", "41",
                "--trusted-workflow-blob", BLOB, "--commit", COMMIT,
                "--run-id", "51", "--task-attempt", "1"]
        with patch("sys.argv", args), patch.object(module, "verify_run") as verify, \
             patch("builtins.print") as printer:
            verify.return_value = {"iteration_tests": {"attempt": 1}}
            self.assertEqual(module.main(), 0)
            self.assertEqual(json.loads(printer.call_args.args[0])["iteration_tests"]["attempt"], 1)
            verify.side_effect = EvidenceError("private-path")
            self.assertEqual(module.main(), 2)
            self.assertEqual(json.loads(printer.call_args.args[0]),
                             {"status": "blocked", "error_type": "EvidenceError"})


    def test_job_freshness_rejects_old_or_missing_timestamp(self):
        job = {"started_at": "1970-01-01T00:01:41Z"}
        module._job_started_after(job, 101)
        for value in ({}, {"started_at": "bad"}, {"started_at": "1970-01-01T00:01:41"},
                      {"started_at": "1970-01-01T00:01:40Z"}):
            with self.subTest(value=value), self.assertRaises(EvidenceError):
                module._job_started_after(value, 101)
        with self.assertRaises(EvidenceError):
            module._job_started_after(job, float("nan"))
