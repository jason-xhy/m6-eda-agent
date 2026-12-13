"""Run one fixed CI suite and retain actual unittest outcomes as JSON evidence."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

from scripts.check_test_coverage import TARGETS, check

ROOT = Path(__file__).resolve().parents[1]
JOBS = {"blackbox": "blackbox-contract", "whitebox": "whitebox-coverage"}
INCLUDE = [f"*/{path}" for path in TARGETS]


class Outcome(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.passed = 0

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed += 1


def _load(suite):
    if suite == "blackbox":
        return unittest.TestSuite([
            unittest.TestLoader().discover(str(ROOT / "tests/blackbox")),
            unittest.TestLoader().discover(str(ROOT / "tests"), pattern="test_cli.py"),
        ])
    return unittest.TestSuite([
        unittest.TestLoader().discover(str(ROOT / "tests"), pattern=pattern)
        for pattern in ("test_mac_companion*.py", "test_mac_orchestrator*.py", "test_ci_evidence.py",
                        "test_coverage_gate.py", "test_iteration_suite_runner.py",
                        "test_named_connectivity.py", "test_generated_capability.py",
                        "test_factory_adapter*.py", "test_factory_core*.py",
                        "test_two_pilot*.py", "test_eprj3_adapter.py",
                        "test_f006_tower.py", "test_project_obligations_closure.py")
    ])


def _identity(suite):
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT,
                                  text=True, timeout=10).strip()
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or sha != os.environ.get("GITHUB_SHA"):
        raise ValueError("checkout does not match CI candidate")
    if os.environ.get("GITHUB_JOB") != JOBS[suite]:
        raise ValueError("wrong CI job")
    run_id = int(os.environ["GITHUB_RUN_ID"])
    attempt = int(os.environ["GITHUB_RUN_ATTEMPT"])
    if min(run_id, attempt) < 1:
        raise ValueError("invalid CI run identity")
    return {"candidate_commit": sha, "run_id": run_id,
            "run_attempt": attempt, "job": JOBS[suite]}


def _clean_tracked():
    return subprocess.run(["git", "diff", "--quiet", "HEAD", "--"],
                          cwd=ROOT, timeout=10, check=False).returncode == 0


def run(suite, output, coverage_output=None):
    identity = _identity(suite)
    if not _clean_tracked():
        raise ValueError("candidate has tracked changes")
    report = {"schema_version": "1", "suite": suite, **identity,
              "status": "blocked", "passed": 0, "failed": 0, "skipped": 0,
              "coverage_gate": None}
    cov = None
    try:
        if suite == "whitebox":
            if coverage_output is None:
                raise ValueError("coverage output required")
            import coverage
            cov = coverage.Coverage(branch=True, include=INCLUDE)
            cov.start()
        try:
            result = unittest.TextTestRunner(verbosity=2, resultclass=Outcome).run(_load(suite))
        finally:
            if cov is not None:
                cov.stop()
        report["passed"] = result.passed
        report["failed"] = len(result.failures) + len(result.errors) + len(result.unexpectedSuccesses)
        report["skipped"] = len(result.skipped) + len(result.expectedFailures)
        if cov is not None:
            cov.json_report(outfile=str(coverage_output))
            report["coverage_gate"] = check(json.loads(coverage_output.read_text()))
        if not _clean_tracked():
            raise ValueError("candidate changed during tests")
        if report["failed"] or report["coverage_gate"] is False:
            report["status"] = "failed"
        elif result.wasSuccessful() and report["passed"] > 0:
            report["status"] = "passed"
    except Exception as exc:
        # Keep the report blocked if discovery, instrumentation, or evidence creation fails.
        print("Suite evidence blocked:", type(exc).__name__, file=sys.stderr)
    output.write_text(json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n",
                      encoding="utf-8")
    print(json.dumps(report, sort_keys=True))
    return 0 if report["status"] == "passed" else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=tuple(JOBS))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--coverage-output", type=Path)
    args = parser.parse_args()
    try:
        return run(args.suite, args.output, args.coverage_output)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        print("Cannot establish CI evidence identity:", type(exc).__name__, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
