"""Verify governed PR attestation envelope, Ed25519 signature, CI runs, and TCB freeze."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.release_steward.steward import (  # noqa: E402
    BUILDER_BRANCH_RE,
    COMMIT_RE,
    DEFAULT_EVALUATOR_ID_REGEX,
    DEFAULT_REQUIRED_JOBS,
    DEFAULT_WORKFLOW_NAME,
    DEFAULT_WORKFLOW_PATH,
    SCHEMA,
    SHA256_RE,
    STATEMENT_KEYS,
    TASK_ID_RE,
    canonical_json,
    find_ed25519_openssl,
    verify_ed25519_signature,
)

PINNED_PUBLIC_KEY_HEX = "023d25f2db106a2413ea37e3e296d752c3c63574db960aed4cbea7cff6f264d2"
EXPECTED_PROJECT_ID = "m6-eda-agent"
ENVELOPE_SCHEMA = "factory-release-attestation-v1"
SIGNATURE_HEX_RE = re.compile(r"^[0-9a-f]{128}$")
FENCED_JSON_RE = re.compile(r"```json\s*\n(.*?)\n```", re.DOTALL)
MAX_PR_BODY_BYTES = 65_536
TCB_PREFIXES = (".github/", "tools/release_steward/")
TCB_EXACT = frozenset({"AGENTS.md"})


class AttestationRejectedError(RuntimeError):
    """Raised when a PR fails one of the P1-P4 verification gates."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _reject_nan(token: str) -> Any:
    raise ValueError(f"non-standard JSON constant {token!r} not allowed")


def _parse_iso8601(ts: object) -> float:
    if not isinstance(ts, str) or not ts:
        raise AttestationRejectedError("CI_RUNS", "missing timestamp in GitHub run payload")
    normalized = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    try:
        return datetime.fromisoformat(normalized).timestamp()
    except ValueError as exc:
        raise AttestationRejectedError("CI_RUNS", f"invalid timestamp {ts!r}") from exc


def default_fetch_json(url: str, token: str | None = None) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "m6-pr-attestation-verifier/1.0",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise AttestationRejectedError("CI_RUNS", f"GitHub HTTP {exc.code} for {url}") from exc
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise AttestationRejectedError("CI_RUNS", f"GitHub API error for {url}: {exc}") from exc


def extract_envelope_from_pr_body(pr_body: str) -> dict[str, Any]:
    if not isinstance(pr_body, str) or len(pr_body.encode("utf-8")) > MAX_PR_BODY_BYTES:
        raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", "PR body missing or exceeds 65536 bytes")
    matches = FENCED_JSON_RE.findall(pr_body)
    found: list[dict[str, Any]] = []
    for block in matches:
        try:
            parsed = json.loads(block, parse_constant=_reject_nan)
        except (ValueError, json.JSONDecodeError) as exc:
            raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", f"malformed JSON block in PR body: {exc}") from exc
        if isinstance(parsed, dict) and parsed.get("schema") == ENVELOPE_SCHEMA:
            found.append(parsed)
    if len(found) != 1:
        raise AttestationRejectedError(
            "STATEMENT_AND_SIGNATURE",
            f"expected exactly 1 {ENVELOPE_SCHEMA} block in PR body, found {len(found)}",
        )
    return found[0]


def _is_tcb_path(path: object) -> bool:
    if not isinstance(path, str) or not path:
        return True
    if path in TCB_EXACT:
        return True
    return any(path.startswith(prefix) for prefix in TCB_PREFIXES)


def verify_pr_attestation(
    *,
    pr_body: str,
    pr_head_sha: str,
    pr_head_ref: str,
    pr_head_repo: str,
    pr_base_ref: str,
    github_repo: str,
    repo_root: Path | None = None,
    pinned_public_key_hex: str = PINNED_PUBLIC_KEY_HEX,
    expected_project_id: str = EXPECTED_PROJECT_ID,
    fetch_json: Callable[[str], Any] | None = None,
    verify_sig: Callable[[str, bytes, bytes], bool] | None = None,
    github_token: str | None = None,
) -> dict[str, Any]:
    root = repo_root or _REPO_ROOT
    fetch_fn = fetch_json or (lambda url: default_fetch_json(url, github_token))
    if verify_sig is None:
        openssl_path = find_ed25519_openssl()
        if not openssl_path:
            raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", "no Ed25519-capable OpenSSL found")
        verify_fn = lambda pub, data, sig: verify_ed25519_signature(pub, data, sig, openssl_path=openssl_path)

    envelope = extract_envelope_from_pr_body(pr_body)
    req_env_keys = {
        "schema",
        "statement",
        "signature_hex",
        "builder_run_id",
        "evaluator_run_id",
        "builder_branch",
        "evaluator_branch",
    }
    if not req_env_keys.issubset(envelope.keys()):
        raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", "attestation envelope missing required keys")

    # P1: PR_METADATA
    if pr_base_ref != "main":
        raise AttestationRejectedError("PR_METADATA", f"base ref must be 'main', got {pr_base_ref!r}")
    if not github_repo or pr_head_repo != github_repo:
        raise AttestationRejectedError("PR_METADATA", "fork PRs are rejected")
    bm = BUILDER_BRANCH_RE.fullmatch(pr_head_ref or "")
    if not bm:
        raise AttestationRejectedError("PR_METADATA", f"invalid head ref {pr_head_ref!r}")
    slug = bm.group("slug")
    if envelope["builder_branch"] != pr_head_ref:
        raise AttestationRejectedError("PR_METADATA", "builder_branch does not match PR_HEAD_REF")
    if envelope["evaluator_branch"] != f"validation/{slug}-evaluator":
        raise AttestationRejectedError("PR_METADATA", "evaluator_branch slug mismatch")
    if not isinstance(pr_head_sha, str) or not COMMIT_RE.fullmatch(pr_head_sha):
        raise AttestationRejectedError("PR_METADATA", "invalid PR_HEAD_SHA")

    # P2: STATEMENT_AND_SIGNATURE
    stmt = envelope["statement"]
    if not isinstance(stmt, dict) or set(stmt.keys()) != STATEMENT_KEYS:
        raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", "statement key set mismatch")
    if stmt["schema"] != SCHEMA:
        raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", "invalid statement schema")
    if stmt["verdict"] != "passed":
        raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", "statement verdict must be 'passed'")
    if stmt["project_id"] != expected_project_id:
        raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", "project_id mismatch")
    if stmt["candidate_commit"] != pr_head_sha:
        raise AttestationRejectedError("PR_METADATA", "statement candidate_commit != PR_HEAD_SHA")
    attempt = stmt["attempt"]
    if type(attempt) is not int or attempt < 1 or attempt > 20:
        raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", "invalid attempt")
    if not isinstance(stmt["task_id"], str) or not TASK_ID_RE.fullmatch(stmt["task_id"]):
        raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", "invalid task_id")
    if not isinstance(stmt["evaluator_id"], str) or not re.fullmatch(DEFAULT_EVALUATOR_ID_REGEX, stmt["evaluator_id"]):
        raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", "invalid evaluator_id")
    if not isinstance(stmt["evidence_sha256"], str) or not SHA256_RE.fullmatch(stmt["evidence_sha256"]):
        raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", "invalid evidence_sha256")

    agents_path = root / "AGENTS.md"
    if not agents_path.is_file():
        raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", "missing AGENTS.md in main checkout")
    expected_rules_sha = hashlib.sha256(agents_path.read_bytes()).hexdigest()
    if stmt["rules_sha256"] != expected_rules_sha:
        raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", "rules_sha256 does not match AGENTS.md on main")

    sig_hex = envelope["signature_hex"]
    if not isinstance(sig_hex, str) or not SIGNATURE_HEX_RE.fullmatch(sig_hex):
        raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", "invalid signature_hex format")
    encoded_stmt, _ = canonical_json(stmt, limit=MAX_PR_BODY_BYTES, field="statement")
    if not verify_fn(pinned_public_key_hex, encoded_stmt.encode("utf-8"), bytes.fromhex(sig_hex)):
        raise AttestationRejectedError("STATEMENT_AND_SIGNATURE", "Ed25519 signature verification failed")

    # P3: CI_RUNS
    b_id = envelope["builder_run_id"]
    e_id = envelope["evaluator_run_id"]
    if type(b_id) is not int or type(e_id) is not int or b_id <= 0 or e_id <= 0 or b_id == e_id:
        raise AttestationRejectedError("CI_RUNS", "invalid or duplicate CI run IDs")
    required_jobs = set(DEFAULT_REQUIRED_JOBS)
    runs_info: dict[str, dict[str, Any]] = {}
    for role, run_id, expected_branch in (
        ("builder", b_id, envelope["builder_branch"]),
        ("evaluator", e_id, envelope["evaluator_branch"]),
    ):
        run_data = fetch_fn(f"https://api.github.com/repos/{github_repo}/actions/runs/{run_id}")
        if run_data.get("status") != "completed" or run_data.get("conclusion") != "success":
            raise AttestationRejectedError("CI_RUNS", f"{role} run {run_id} did not succeed")
        if run_data.get("event") != "push":
            raise AttestationRejectedError("CI_RUNS", f"{role} run {run_id} event must be 'push'")
        if run_data.get("head_sha") != pr_head_sha:
            raise AttestationRejectedError("CI_RUNS", f"{role} run {run_id} head_sha mismatch")
        if run_data.get("head_branch") != expected_branch:
            raise AttestationRejectedError("CI_RUNS", f"{role} run {run_id} head_branch mismatch")
        if run_data.get("path") != DEFAULT_WORKFLOW_PATH or run_data.get("name") != DEFAULT_WORKFLOW_NAME:
            raise AttestationRejectedError("CI_RUNS", f"{role} run {run_id} workflow mismatch")
        jobs_data = fetch_fn(f"https://api.github.com/repos/{github_repo}/actions/runs/{run_id}/jobs?per_page=100")
        jobs = jobs_data.get("jobs", [])
        conclusions = {j.get("name"): j.get("conclusion") for j in jobs if isinstance(j, dict)}
        if not required_jobs.issubset(conclusions.keys()):
            raise AttestationRejectedError("CI_RUNS", f"{role} run {run_id} missing required jobs")
        if any(conclusions.get(j) != "success" for j in required_jobs):
            raise AttestationRejectedError("CI_RUNS", f"{role} run {run_id} has non-success required job")
        runs_info[role] = run_data
    if _parse_iso8601(runs_info["evaluator"].get("created_at")) <= _parse_iso8601(runs_info["builder"].get("created_at")):
        raise AttestationRejectedError("CI_RUNS", "evaluator run must be strictly after builder run")

    # P4: TCB_AND_ANCESTRY
    compare = fetch_fn(f"https://api.github.com/repos/{github_repo}/compare/main...{pr_head_sha}")
    if compare.get("status") != "ahead" or compare.get("behind_by") != 0:
        raise AttestationRejectedError("TCB_AND_ANCESTRY", "candidate must be strictly ahead of main with behind_by == 0")
    files = compare.get("files")
    if not isinstance(files, list) or len(files) == 0 or len(files) >= 300:
        raise AttestationRejectedError("TCB_AND_ANCESTRY", "compare files empty or truncated (>=300)")
    for entry in files:
        if not isinstance(entry, dict):
            raise AttestationRejectedError("TCB_AND_ANCESTRY", "invalid file entry in compare payload")
        if _is_tcb_path(entry.get("filename")) or (
            entry.get("previous_filename") is not None and _is_tcb_path(entry.get("previous_filename"))
        ):
            raise AttestationRejectedError("TCB_MODIFIED", f"TCB path touched: {entry.get('filename')!r}")

    main_wfs = fetch_fn(f"https://api.github.com/repos/{github_repo}/contents/.github/workflows?ref=main")
    cand_wfs = fetch_fn(f"https://api.github.com/repos/{github_repo}/contents/.github/workflows?ref={pr_head_sha}")
    if not isinstance(main_wfs, list) or not isinstance(cand_wfs, list):
        raise AttestationRejectedError("TCB_AND_ANCESTRY", "invalid workflows directory listing")
    main_map = {item.get("path"): item.get("sha") for item in main_wfs if isinstance(item, dict)}
    cand_map = {item.get("path"): item.get("sha") for item in cand_wfs if isinstance(item, dict)}
    if main_map != cand_map:
        raise AttestationRejectedError("TCB_MODIFIED", "workflow directory differs between main and candidate")

    return {
        "status": "verified",
        "task_id": stmt["task_id"],
        "attempt": attempt,
        "candidate_commit": pr_head_sha,
        "evaluator_id": stmt["evaluator_id"],
        "builder_run_id": b_id,
        "evaluator_run_id": e_id,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify governed PR attestation")
    parser.add_argument("--repo-root", default=str(_REPO_ROOT))
    args = parser.parse_args(argv)
    try:
        res = verify_pr_attestation(
            pr_body=os.environ.get("PR_BODY", ""),
            pr_head_sha=os.environ.get("PR_HEAD_SHA", ""),
            pr_head_ref=os.environ.get("PR_HEAD_REF", ""),
            pr_head_repo=os.environ.get("PR_HEAD_REPO", ""),
            pr_base_ref=os.environ.get("PR_BASE_REF", ""),
            github_repo=os.environ.get("GITHUB_REPO", ""),
            repo_root=Path(args.repo_root),
            github_token=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"),
        )
        print(json.dumps(res, indent=2, sort_keys=True))
        return 0
    except AttestationRejectedError as exc:
        print(json.dumps({"status": "rejected", "code": exc.code, "detail": exc.detail}, indent=2, sort_keys=True))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
