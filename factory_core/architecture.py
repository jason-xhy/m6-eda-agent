"""Validate F005 architecture review reports. Metadata only; semantics need an independent reviewer."""
from __future__ import annotations

import re

from factory_core.task import ACTOR_ID

CHECK_ITEMS = (
    "separation",
    "layering",
    "decoupling",
    "state_boundaries",
    "independence",
    "maintainability",
)
VERDICTS = frozenset({"passed", "failed", "blocked", "not_applicable"})
_ROLES = frozenset({"builder", "evaluator"})
_FIELDS = frozenset({
    "schema_version",
    "role",
    "task_id",
    "attempt",
    "base_commit",
    "candidate_commit",
    "rules_sha256",
    "reviewer_id",
    "workspace_id",
    "items",
    "residual_violations",
    "uncovered",
})
_ITEM_FIELDS = frozenset({"verdict", "reason", "evidence"})
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _check_string_list(values: object, *, field: str, min_len: int, max_len: int = 50,
                       max_item_len: int = 500) -> list[str]:
    if not isinstance(values, list) or not min_len <= len(values) <= max_len:
        raise ValueError(f"invalid {field} list")
    for item in values:
        if not isinstance(item, str) or not item.strip() or len(item) > max_item_len:
            raise ValueError(f"invalid {field} entry")
    return values


def validate_architecture_report(report: object, *, role: str, task_id: str, attempt: int,
                                 candidate_commit: str, rules_sha256: str) -> dict:
    """Validate an F005 architecture review report against its expected task binding."""
    if not isinstance(report, dict) or set(report) != _FIELDS:
        raise ValueError("invalid architecture report fields")
    if report["schema_version"] != "1":
        raise ValueError("unsupported architecture report schema_version")
    if not isinstance(report["role"], str) or report["role"] not in _ROLES or report["role"] != role:
        raise ValueError("architecture report role mismatch")
    if report["task_id"] != task_id:
        raise ValueError("architecture report task_id mismatch")
    if type(report["attempt"]) is not int or report["attempt"] != attempt:
        raise ValueError("architecture report attempt mismatch")
    base_commit = report["base_commit"]
    if not isinstance(base_commit, str) or not _COMMIT.fullmatch(base_commit):
        raise ValueError("invalid architecture report base_commit")
    cand = report["candidate_commit"]
    if not isinstance(cand, str) or not _COMMIT.fullmatch(cand) or cand != candidate_commit:
        raise ValueError("architecture report candidate_commit mismatch")
    if base_commit == cand:
        raise ValueError("architecture report base_commit must differ from candidate_commit")
    rules = report["rules_sha256"]
    if not isinstance(rules, str) or not _SHA256.fullmatch(rules) or rules != rules_sha256:
        raise ValueError("architecture report rules_sha256 mismatch")
    reviewer = report["reviewer_id"]
    workspace = report["workspace_id"]
    if (not isinstance(reviewer, str) or not ACTOR_ID.fullmatch(reviewer)
            or not isinstance(workspace, str) or not ACTOR_ID.fullmatch(workspace)):
        raise ValueError("invalid architecture report reviewer or workspace identity")
    items = report["items"]
    if not isinstance(items, dict) or set(items) != set(CHECK_ITEMS):
        raise ValueError("architecture report must cover all six F005 check items")
    for name in CHECK_ITEMS:
        entry = items[name]
        if not isinstance(entry, dict) or set(entry) != _ITEM_FIELDS:
            raise ValueError(f"invalid architecture check item: {name}")
        if not isinstance(entry["verdict"], str) or entry["verdict"] not in VERDICTS:
            raise ValueError(f"invalid verdict for architecture check item: {name}")
        reason = entry["reason"]
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 2000:
            raise ValueError(f"invalid reason for architecture check item: {name}")
        _check_string_list(entry["evidence"], field=f"{name}.evidence", min_len=1)
    _check_string_list(report["residual_violations"], field="residual_violations", min_len=0)
    _check_string_list(report["uncovered"], field="uncovered", min_len=0)
    return report


def architecture_passed(report: dict) -> bool:
    """Return True when residual_violations is empty, no item fails, and at least one passes.

    Per AGENTS.md F005, ``residual_violations`` holds blocking violations while
    ``uncovered`` is a mandatory non-blocking disclosure of unexamined boundaries.
    """
    if report["residual_violations"]:
        return False
    verdicts = [report["items"][name]["verdict"] for name in CHECK_ITEMS]
    return all(v in ("passed", "not_applicable") for v in verdicts) and any(v == "passed" for v in verdicts)
