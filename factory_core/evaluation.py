"""Validate iteration report metadata independently of its storage and CI backend."""

import re

_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_RUN_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{2,159}$")
TEST_SUITES = ("blackbox", "whitebox")


def iteration_reports(evidence: dict, attempt: int, *, candidate: str | None = None) -> dict:
    """Validate metadata only. A trusted runner must verify report bytes and provenance."""
    tests = evidence.get("iteration_tests") if isinstance(evidence, dict) else None
    if not isinstance(tests, dict) or set(tests) != {"attempt", "candidate_commit", *TEST_SUITES}:
        raise ValueError("both blackbox and whitebox iteration reports required")
    if type(tests["attempt"]) is not int or tests["attempt"] != attempt:
        raise ValueError("test evidence belongs to a different attempt")
    commit = tests["candidate_commit"]
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        raise ValueError("invalid candidate commit")
    if candidate is not None and candidate != commit:
        raise ValueError("evaluation candidate does not match submission")
    refs = set()
    for suite in TEST_SUITES:
        report = tests[suite]
        if (not isinstance(report, dict) or
                set(report) != {"status", "run_ref", "report_sha256", "passed", "failed", "skipped"}):
            raise ValueError("invalid iteration test report")
        status = report["status"]
        if status not in ("passed", "failed", "blocked"):
            raise ValueError("invalid iteration test status")
        ref, digest = report["run_ref"], report["report_sha256"]
        if (not isinstance(ref, str) or not _RUN_REF.fullmatch(ref)
                or not isinstance(digest, str) or not _SHA256.fullmatch(digest)):
            raise ValueError("invalid test run reference or report digest")
        if ref in refs:
            raise ValueError("blackbox and whitebox require distinct run references")
        refs.add(ref)
        if any(type(report[key]) is not int or not 0 <= report[key] <= 1_000_000
               for key in ("passed", "failed", "skipped")):
            raise ValueError("invalid iteration test counts")
        if status == "passed" and (report["passed"] == 0 or report["failed"] != 0):
            raise ValueError("passing report must contain executed passing tests and no failures")
        if status == "failed" and report["failed"] == 0:
            raise ValueError("failed report must contain failed tests")
    return tests


def both_passed(reports: dict) -> bool:
    return all(reports[suite]["status"] == "passed" for suite in TEST_SUITES)
