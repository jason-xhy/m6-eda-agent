"""Read-only CI evidence verifier for a locally pinned GitHub workflow.

The verifier itself and the workflow pin must come from a trusted reviewed
checkout, not from the candidate being evaluated. Job/artifact metadata must
come directly from authenticated GitHub, never from a task or model claim.
CI is not proof of an independent evaluator identity or real Mac/EDA behavior.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import re
import shutil
import stat
import subprocess
import zipfile
from dataclasses import dataclass
from datetime import datetime

JOBS = {"blackbox": "blackbox-contract", "whitebox": "whitebox-coverage"}
WORKFLOW_PATH = ".github/workflows/test.yml"
MAX_ARCHIVE = 2 * 1024 * 1024
MAX_REPORT = 8192
_SHA = re.compile(r"^[0-9a-f]{40}$")
_REPO = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


class EvidenceError(ValueError):
    pass


def _require(condition, message):
    if not condition:
        raise EvidenceError(message)


def _positive(value):
    return type(value) is int and 0 < value < 2**63


def _unique(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise EvidenceError("duplicate report key")
        result[k] = v
    return result


@dataclass(frozen=True)
class Policy:
    repository: str
    workflow_id: int
    workflow_blob_sha: str

    def __post_init__(self):
        _require(isinstance(self.repository, str) and _REPO.fullmatch(self.repository)
                 and all(part not in (".", "..") for part in self.repository.split("/")),
                 "invalid repository")
        _require(_positive(self.workflow_id), "invalid workflow ID")
        _require(isinstance(self.workflow_blob_sha, str) and _SHA.fullmatch(self.workflow_blob_sha),
                 "invalid locally trusted workflow blob SHA")


def _validate_run(policy, commit, run_id, run, workflow):
    _require(isinstance(commit, str) and _SHA.fullmatch(commit) and _positive(run_id),
             "invalid candidate or run ID")
    _require(isinstance(run, dict) and run.get("id") == run_id
             and run.get("head_sha") == commit and run.get("workflow_id") == policy.workflow_id
             and run.get("path") == WORKFLOW_PATH and run.get("event") == "push"
             and run.get("status") == "completed" and run.get("conclusion") == "success"
             and _positive(run.get("run_attempt")), "unverified CI run")
    for key in ("repository", "head_repository"):
        obj = run.get(key)
        _require(isinstance(obj, dict) and obj.get("full_name") == policy.repository
                 and _positive(obj.get("id")), "CI repository mismatch")
    _require(run["repository"]["id"] == run["head_repository"]["id"], "CI repository ID mismatch")
    _require(isinstance(workflow, dict) and workflow.get("type") == "file"
             and workflow.get("path") == WORKFLOW_PATH
             and workflow.get("sha") == policy.workflow_blob_sha,
             "candidate workflow differs from locally trusted workflow")
    return run["run_attempt"]


def verify_report(policy, *, commit, run_id, suite, run, workflow, job, artifact, archive):
    """Validate an exact run/job/artifact and return actual F003-compatible test counts."""
    _require(isinstance(suite, str) and suite in JOBS, "unknown test suite")
    attempt = _validate_run(policy, commit, run_id, run, workflow)
    _require(isinstance(job, dict) and _positive(job.get("id"))
             and job.get("name") == JOBS[suite] and job.get("head_sha") == commit
             and job.get("run_id") == run_id and job.get("run_attempt") == attempt
             and job.get("status") == "completed" and job.get("conclusion") == "success",
             "test job did not pass on this attempt")
    _require(isinstance(artifact, dict) and _positive(artifact.get("id"))
             and artifact.get("name") == f"iteration-{suite}-{attempt}"
             and artifact.get("expired") is False, "wrong or expired test artifact")
    origin = artifact.get("workflow_run")
    _require(isinstance(origin, dict) and origin.get("id") == run_id
             and origin.get("head_sha") == commit
             and origin.get("repository_id") == run["repository"]["id"]
             and origin.get("head_repository_id") == run["head_repository"]["id"],
             "artifact origin mismatch")
    _require(isinstance(archive, bytes) and 0 < len(archive) <= MAX_ARCHIVE
             and artifact.get("size_in_bytes") == len(archive),
             "invalid archive size")
    _require(artifact.get("digest") == "sha256:" + hashlib.sha256(archive).hexdigest(),
             "archive digest mismatch")
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            entries = z.infolist()
            _require(len(entries) == 1, "unexpected archive entries")
            info = entries[0]
            _require(info.filename == f"{suite}-evidence.json" and not info.is_dir()
                     and not stat.S_ISLNK(info.external_attr >> 16)
                     and 0 < info.file_size <= MAX_REPORT, "invalid report archive member")
            with z.open(info) as stream:
                raw = stream.read(MAX_REPORT + 1)
            _require(len(raw) == info.file_size, "report size mismatch")
        report = json.loads(raw, object_pairs_hook=_unique)
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile, NotImplementedError) as exc:
        if isinstance(exc, EvidenceError):
            raise
        raise EvidenceError("invalid report archive or JSON") from exc
    fields = {"schema_version", "suite", "candidate_commit", "run_id", "run_attempt",
              "job", "status", "passed", "failed", "skipped", "coverage_gate"}
    _require(isinstance(report, dict) and set(report) == fields
             and report["schema_version"] == "1" and report["suite"] == suite
             and report["candidate_commit"] == commit and _positive(report["run_id"])
             and report["run_id"] == run_id and _positive(report["run_attempt"])
             and report["run_attempt"] == attempt and report["job"] == JOBS[suite]
             and report["status"] == "passed", "report identity or status mismatch")
    _require(all(type(report[k]) is int and 0 <= report[k] <= 1_000_000
                 for k in ("passed", "failed", "skipped"))
             and report["passed"] > 0 and report["failed"] == 0,
             "report did not contain passing tests")
    _require(report["coverage_gate"] is (True if suite == "whitebox" else None),
             "coverage gate not satisfied")
    return {"status": "passed", "run_ref": f"github:{job['id']}:{attempt}",
            "report_sha256": hashlib.sha256(raw).hexdigest(),
            **{k: report[k] for k in ("passed", "failed", "skipped")}}


def _gh(endpoint, *, binary=False):
    gh = shutil.which("gh")
    _require(gh is not None and os.path.isabs(gh), "GitHub CLI unavailable")
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ}
    env.update({"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1"})
    try:
        response = subprocess.run(
            [gh, "api", "--hostname", "github.com", "--method", "GET", endpoint],
            env=env, cwd="/", capture_output=True, timeout=30, check=False,
        )
        _require(response.returncode == 0 and 0 < len(response.stdout) <= MAX_ARCHIVE,
                 "GitHub response unavailable or oversized")
        return response.stdout if binary else json.loads(response.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        if isinstance(exc, EvidenceError):
            raise
        raise EvidenceError("GitHub read failed") from exc


def _job_started_after(job, not_before):
    if not_before is None:
        return
    _require(type(not_before) in (int, float) and math.isfinite(not_before)
             and not_before >= 0, "invalid freshness threshold")
    try:
        value = datetime.fromisoformat(job["started_at"].replace("Z", "+00:00"))
        _require(value.tzinfo is not None, "job start time has no timezone")
        _require(value.timestamp() >= not_before, "test run predates current iteration")
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError) as exc:
        if isinstance(exc, EvidenceError):
            raise
        raise EvidenceError("invalid job start timestamp") from exc


def verify_run(policy, *, commit, run_id, task_attempt, get=_gh, not_before=None):
    """Fetch evidence from a pinned workflow; do not execute any candidate code."""
    _require(isinstance(commit, str) and _SHA.fullmatch(commit) and _positive(run_id)
             and _positive(task_attempt), "invalid candidate or attempt")
    prefix = f"repos/{policy.repository}"
    run = get(f"{prefix}/actions/runs/{run_id}")
    workflow = get(f"{prefix}/contents/{WORKFLOW_PATH}?ref={commit}")
    attempt = _validate_run(policy, commit, run_id, run, workflow)
    jobs = get(f"{prefix}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
    artifacts = get(f"{prefix}/actions/runs/{run_id}/artifacts?per_page=100")
    for data, key in ((jobs, "jobs"), (artifacts, "artifacts")):
        _require(isinstance(data, dict) and isinstance(data.get(key), list)
                 and type(data.get("total_count")) is int
                 and data["total_count"] == len(data[key]) <= 100,
                 "missing, truncated or oversized CI listing")
    result = {"attempt": task_attempt, "candidate_commit": commit}
    for suite, name in JOBS.items():
        matches = [j for j in jobs["jobs"] if isinstance(j, dict) and j.get("name") == name]
        candidates = [a for a in artifacts["artifacts"] if isinstance(a, dict)
                      and a.get("name") == f"iteration-{suite}-{attempt}"]
        _require(len(matches) == len(candidates) == 1, "missing or ambiguous test evidence")
        _job_started_after(matches[0], not_before)
        artifact = candidates[0]
        _require(_positive(artifact.get("id")) and type(artifact.get("size_in_bytes")) is int
                 and 0 < artifact["size_in_bytes"] <= MAX_ARCHIVE, "invalid artifact download pin")
        archive = get(f"{prefix}/actions/artifacts/{artifact['id']}/zip", binary=True)
        result[suite] = verify_report(policy, commit=commit, run_id=run_id, suite=suite,
                                      run=run, workflow=workflow, job=matches[0],
                                      artifact=artifact, archive=archive)
    return {"iteration_tests": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", required=True)
    parser.add_argument("--workflow-id", type=int, required=True)
    parser.add_argument("--trusted-workflow-blob", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--task-attempt", type=int, required=True)
    args = parser.parse_args()
    try:
        policy = Policy(args.repository, args.workflow_id, args.trusted_workflow_blob)
        result = verify_run(policy, commit=args.commit, run_id=args.run_id,
                            task_attempt=args.task_attempt)
        print(json.dumps(result, sort_keys=True))
        return 0
    except (EvidenceError, OSError, TypeError, KeyError) as exc:
        print(json.dumps({"status": "blocked", "error_type": type(exc).__name__}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
