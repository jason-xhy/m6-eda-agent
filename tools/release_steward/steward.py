"""Deterministic policy-gated Ed25519 Release Steward for governed acceptance."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

SCHEMA = "factory-evaluation-attestation-v1"
STATEMENT_KEYS = frozenset({
    "attempt",
    "candidate_commit",
    "evaluator_id",
    "evaluator_workspace_id",
    "evidence_sha256",
    "project_id",
    "rules_sha256",
    "schema",
    "task_id",
    "verdict",
})
DEFAULT_REQUIRED_JOBS = (
    "test",
    "whitebox-coverage",
    "updater-contract",
    "mcp-contract",
    "blackbox-contract",
)
DEFAULT_EVALUATOR_ID_REGEX = r"^antigravity-evaluator-[0-9a-f]{8}$"
REQUEST_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,80}$")
TASK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
BUILDER_BRANCH_RE = re.compile(r"^validation/(?P<slug>[a-z0-9-]+)-builder$")
EVALUATOR_BRANCH_RE = re.compile(r"^validation/(?P<slug>[a-z0-9-]+)-evaluator$")
ED25519_SPKI_PREFIX = bytes.fromhex("302a300506032b6570032100")
MAX_FILE_BYTES = 1_048_576


class NetworkDeferredError(RuntimeError):
    """Raised when a transient network/API failure defers evaluation."""


class CheckRejectedError(RuntimeError):
    """Raised when a deterministic policy check rejects a request."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def canonical_json(value: object, *, limit: int = 10_000_000, field: str = "value") -> tuple[str, str]:
    """Serialize value as canonical UTF-8 JSON and return (encoded, sha256_hex)."""
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be JSON-compatible data") from exc
    raw = encoded.encode("utf-8")
    if len(raw) > limit:
        raise ValueError(f"{field} exceeds size limit")
    return encoded, hashlib.sha256(raw).hexdigest()


def _parse_iso8601(ts: object) -> float:
    if not isinstance(ts, str) or not ts:
        raise CheckRejectedError("CI_RUNS", "missing timestamp in GitHub run payload")
    normalized = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    try:
        return datetime.fromisoformat(normalized).timestamp()
    except ValueError as exc:
        raise CheckRejectedError("CI_RUNS", f"invalid timestamp {ts!r}") from exc


def _read_regular_file(path: Path, max_bytes: int = MAX_FILE_BYTES) -> bytes:
    if path.is_symlink() or not path.exists() or not path.is_file():
        raise CheckRejectedError("STATEMENT_FORMAT", f"invalid or symlinked file: {path.name}")
    size = path.stat().st_size
    if size <= 0 or size > max_bytes:
        raise CheckRejectedError("STATEMENT_FORMAT", f"file size out of bounds: {path.name}")
    return path.read_bytes()


def default_fetch_json(url: str, token_file: str | None = None) -> dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "m6-release-steward/1.0",
    }
    if token_file:
        tp = Path(token_file)
        if tp.is_file() and not tp.is_symlink():
            tok = tp.read_text(encoding="utf-8").strip()
            if tok:
                headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code >= 500 or exc.code in (403, 429):
            raise NetworkDeferredError(f"GitHub HTTP {exc.code} for {url}") from exc
        raise CheckRejectedError("CI_RUNS", f"GitHub HTTP {exc.code} for {url}") from exc
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise NetworkDeferredError(f"GitHub network error for {url}: {exc}") from exc


def default_sign_bytes(data: bytes, *, openssl_path: str, key_path: str) -> bytes:
    with tempfile.TemporaryDirectory() as tmpdir:
        stmt_file = Path(tmpdir) / "statement.bin"
        stmt_file.write_bytes(data)
        res = subprocess.run(
            [openssl_path, "pkeyutl", "-sign", "-inkey", key_path, "-rawin", "-in", str(stmt_file)],
            capture_output=True,
        )
        if res.returncode != 0:
            raise RuntimeError(f"openssl sign failed: {res.stderr.decode('utf-8', errors='replace').strip()}")
        if len(res.stdout) != 64:
            raise RuntimeError(f"expected 64-byte Ed25519 signature, got {len(res.stdout)}")
        return res.stdout


def verify_ed25519_signature(
    public_key_hex: str,
    statement_bytes: bytes,
    signature_bytes: bytes,
    *,
    openssl_path: str = "/opt/local/bin/openssl",
) -> bool:
    if len(signature_bytes) != 64:
        return False
    try:
        pub_bytes = bytes.fromhex(public_key_hex)
    except ValueError:
        return False
    if len(pub_bytes) != 32:
        return False
    der_pub = ED25519_SPKI_PREFIX + pub_bytes
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        pub_file = tmp / "pub.der"
        stmt_file = tmp / "stmt.bin"
        sig_file = tmp / "sig.bin"
        pub_file.write_bytes(der_pub)
        stmt_file.write_bytes(statement_bytes)
        sig_file.write_bytes(signature_bytes)
        res = subprocess.run(
            [
                openssl_path,
                "pkeyutl",
                "-verify",
                "-pubin",
                "-keyform",
                "DER",
                "-inkey",
                str(pub_file),
                "-rawin",
                "-in",
                str(stmt_file),
                "-sigfile",
                str(sig_file),
            ],
            capture_output=True,
        )
        return res.returncode == 0


def _load_json_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _save_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _append_audit(state_dir: Path, entry: dict[str, Any]) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    audit_path = state_dir / "audit.jsonl"
    with audit_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")


def _validate_statement(stmt_bytes: bytes, config: dict[str, Any]) -> dict[str, Any]:
    try:
        stmt = json.loads(stmt_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CheckRejectedError("STATEMENT_FORMAT", "statement.bin is not valid UTF-8 JSON") from exc
    if not isinstance(stmt, dict) or set(stmt.keys()) != STATEMENT_KEYS:
        raise CheckRejectedError("STATEMENT_FORMAT", "statement.bin key set mismatch")
    encoded, _ = canonical_json(stmt, limit=MAX_FILE_BYTES, field="statement")
    if encoded.encode("utf-8") != stmt_bytes:
        raise CheckRejectedError("STATEMENT_FORMAT", "statement.bin is not canonical UTF-8 JSON")
    if stmt["schema"] != SCHEMA:
        raise CheckRejectedError("STATEMENT_FORMAT", f"unexpected schema: {stmt['schema']!r}")
    if stmt["verdict"] != "passed":
        raise CheckRejectedError("STATEMENT_FORMAT", f"verdict must be 'passed', got {stmt['verdict']!r}")
    if stmt["project_id"] != config["project_id"]:
        raise CheckRejectedError("STATEMENT_FORMAT", "project_id mismatch")
    if stmt["rules_sha256"] not in config.get("rules_sha256_allowlist", []):
        raise CheckRejectedError("STATEMENT_FORMAT", "rules_sha256 not in allowlist")
    if not isinstance(stmt["candidate_commit"], str) or not COMMIT_RE.fullmatch(stmt["candidate_commit"]):
        raise CheckRejectedError("STATEMENT_FORMAT", "invalid candidate_commit")
    if not isinstance(stmt["task_id"], str) or not TASK_ID_RE.fullmatch(stmt["task_id"]):
        raise CheckRejectedError("STATEMENT_FORMAT", "invalid task_id")
    attempt = stmt["attempt"]
    if type(attempt) is not int or attempt < 1 or attempt > 20:
        raise CheckRejectedError("STATEMENT_FORMAT", "invalid attempt")
    return stmt


def _validate_evidence(ev_bytes: bytes, stmt: dict[str, Any]) -> None:
    try:
        evidence = json.loads(ev_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CheckRejectedError("EVIDENCE_HASH", "evidence.json is not valid UTF-8 JSON") from exc
    _, ev_sha = canonical_json(evidence, limit=MAX_FILE_BYTES, field="evidence")
    if ev_sha != stmt["evidence_sha256"]:
        raise CheckRejectedError("EVIDENCE_HASH", "evidence canonical SHA-256 does not match statement")


def _validate_ci_runs(
    req: dict[str, Any],
    stmt: dict[str, Any],
    config: dict[str, Any],
    fetch_json: Callable[[str], dict[str, Any]],
) -> None:
    required_keys = {"builder_run_id", "evaluator_run_id", "builder_branch", "evaluator_branch"}
    if not isinstance(req, dict) or not required_keys.issubset(req.keys()):
        raise CheckRejectedError("CI_RUNS", "request.json missing required fields")
    b_id = req["builder_run_id"]
    e_id = req["evaluator_run_id"]
    b_branch = req["builder_branch"]
    e_branch = req["evaluator_branch"]
    if type(b_id) is not int or type(e_id) is not int or b_id <= 0 or e_id <= 0:
        raise CheckRejectedError("CI_RUNS", "run IDs must be positive integers")
    if b_id == e_id:
        raise CheckRejectedError("CI_RUNS", "builder_run_id and evaluator_run_id must be distinct")
    if not isinstance(b_branch, str) or not isinstance(e_branch, str):
        raise CheckRejectedError("CI_RUNS", "branch names must be strings")
    bm = BUILDER_BRANCH_RE.fullmatch(b_branch)
    em = EVALUATOR_BRANCH_RE.fullmatch(e_branch)
    if not bm or not em or bm.group("slug") != em.group("slug"):
        raise CheckRejectedError("CI_RUNS", "builder/evaluator branch slug mismatch")

    repo = config["repo"]
    candidate = stmt["candidate_commit"]
    required_jobs = set(config.get("required_jobs", DEFAULT_REQUIRED_JOBS))

    runs_info: dict[str, dict[str, Any]] = {}
    for role, run_id, expected_branch in (("builder", b_id, b_branch), ("evaluator", e_id, e_branch)):
        run_url = f"https://api.github.com/repos/{repo}/actions/runs/{run_id}"
        jobs_url = f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/jobs?per_page=100"
        run_data = fetch_json(run_url)
        if run_data.get("status") != "completed" or run_data.get("conclusion") != "success":
            raise CheckRejectedError("CI_RUNS", f"{role} run {run_id} did not complete successfully")
        if run_data.get("event") != "push":
            raise CheckRejectedError("CI_RUNS", f"{role} run {run_id} event must be 'push'")
        if run_data.get("head_sha") != candidate:
            raise CheckRejectedError("CI_RUNS", f"{role} run {run_id} head_sha mismatch")
        if run_data.get("head_branch") != expected_branch:
            raise CheckRejectedError("CI_RUNS", f"{role} run {run_id} head_branch mismatch")

        jobs_data = fetch_json(jobs_url)
        jobs = jobs_data.get("jobs", [])
        job_conclusions = {j.get("name"): j.get("conclusion") for j in jobs if isinstance(j, dict)}
        missing = required_jobs - set(job_conclusions.keys())
        if missing:
            raise CheckRejectedError("CI_RUNS", f"{role} run {run_id} missing required jobs: {sorted(missing)}")
        failed = [name for name in required_jobs if job_conclusions.get(name) != "success"]
        if failed:
            raise CheckRejectedError("CI_RUNS", f"{role} run {run_id} failed jobs: {sorted(failed)}")
        runs_info[role] = run_data

    b_created = _parse_iso8601(runs_info["builder"].get("created_at"))
    e_created = _parse_iso8601(runs_info["evaluator"].get("created_at"))
    if e_created <= b_created:
        raise CheckRejectedError("CI_RUNS", "evaluator run created_at must be strictly after builder run")


def _validate_main_ancestry(
    stmt: dict[str, Any],
    config: dict[str, Any],
    fetch_json: Callable[[str], dict[str, Any]],
) -> None:
    repo = config["repo"]
    candidate = stmt["candidate_commit"]
    url = f"https://api.github.com/repos/{repo}/compare/main...{candidate}"
    data = fetch_json(url)
    if data.get("status") not in ("ahead", "identical"):
        raise CheckRejectedError("MAIN_ANCESTRY", f"candidate not ahead/identical to main: {data.get('status')!r}")


def _validate_evaluator_id(stmt: dict[str, Any], config: dict[str, Any]) -> None:
    ev_id = stmt["evaluator_id"]
    pattern = config.get("evaluator_id_regex", DEFAULT_EVALUATOR_ID_REGEX)
    if not isinstance(ev_id, str) or not re.fullmatch(pattern, ev_id):
        raise CheckRejectedError("EVALUATOR_ID", f"evaluator_id does not match policy regex: {ev_id!r}")
    if ev_id in set(config.get("evaluator_id_denylist", [])):
        raise CheckRejectedError("EVALUATOR_ID", f"evaluator_id is denylisted: {ev_id!r}")


def _check_veto(veto_dir: Path, request_name: str) -> None:
    if (veto_dir / "ALL").exists() or (veto_dir / request_name).exists():
        raise CheckRejectedError("VETOED", f"veto marker present for {request_name}")


def evaluate_request(
    request_dir: Path,
    config: dict[str, Any],
    *,
    dry_run: bool = False,
    fetch_json: Callable[[str], dict[str, Any]] | None = None,
    sign_bytes: Callable[[bytes], bytes] | None = None,
    verify_sig: Callable[[str, bytes, bytes], bool] | None = None,
    now: Callable[[], float] | None = None,
) -> dict[str, Any]:
    req_name = request_dir.name
    now_fn = now or time.time
    fetch_fn = fetch_json or (lambda url: default_fetch_json(url, config.get("github_token_file")))
    openssl_path = config.get("openssl_path", "/opt/local/bin/openssl")
    sign_fn = sign_bytes or (lambda data: default_sign_bytes(data, openssl_path=openssl_path, key_path=config["key_path"]))
    verify_fn = verify_sig or (
        lambda pub, data, sig: verify_ed25519_signature(pub, data, sig, openssl_path=openssl_path)
    )

    outbox_dir = Path(config["outbox_dir"])
    state_dir = Path(config["state_dir"])
    veto_dir = Path(config["veto_dir"])

    def _record_reject(code: str, detail: str) -> dict[str, Any]:
        payload = {"request": req_name, "status": "rejected", "code": code, "detail": detail, "ts": now_fn()}
        if not dry_run:
            _save_json_atomic(outbox_dir / f"{req_name}.rejected.json", payload)
            _append_audit(state_dir, payload)
        return payload

    if not REQUEST_NAME_RE.fullmatch(req_name) or request_dir.is_symlink() or not request_dir.is_dir():
        return _record_reject("STATEMENT_FORMAT", "invalid request directory name or symlink")

    try:
        stmt_bytes = _read_regular_file(request_dir / "statement.bin")
        ev_bytes = _read_regular_file(request_dir / "evidence.json")
        req_bytes = _read_regular_file(request_dir / "request.json")
        try:
            req_data = json.loads(req_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CheckRejectedError("CI_RUNS", "request.json is not valid UTF-8 JSON") from exc

        stmt = _validate_statement(stmt_bytes, config)
        _validate_evidence(ev_bytes, stmt)
        _validate_evaluator_id(stmt, config)
        _validate_ci_runs(req_data, stmt, config, fetch_fn)
        _validate_main_ancestry(stmt, config, fetch_fn)
        _check_veto(veto_dir, req_name)

        stmt_sha = hashlib.sha256(stmt_bytes).hexdigest()
        replay_key = f"{stmt['project_id']}/{stmt['task_id']}/{stmt['attempt']}"
        signed_state_path = state_dir / "signed.json"
        signed_state = _load_json_state(signed_state_path)
        if replay_key in signed_state:
            existing = signed_state[replay_key]
            if existing.get("statement_sha256") != stmt_sha:
                raise CheckRejectedError("REPLAY_CONFLICT", f"conflicting statement for {replay_key}")
            if not dry_run:
                (outbox_dir / f"{req_name}.sig.hex").write_text(existing["signature_hex"] + "\n", encoding="utf-8")
                _save_json_atomic(outbox_dir / f"{req_name}.attestation.json", existing)
            return {"request": req_name, "status": "signed_idempotent", "statement_sha256": stmt_sha}

        if dry_run:
            return {"request": req_name, "status": "checks_passed_dry_run", "statement_sha256": stmt_sha}

        pending_path = state_dir / "pending.json"
        pending_state = _load_json_state(pending_path)
        cur_now = now_fn()
        window = int(config.get("veto_window_seconds", 1800))
        entry = pending_state.get(req_name)
        if not entry or entry.get("statement_sha256") != stmt_sha:
            pending_state[req_name] = {"statement_sha256": stmt_sha, "first_pass_at": cur_now}
            _save_json_atomic(pending_path, pending_state)
            res = {"request": req_name, "status": "pending_veto_window", "first_pass_at": cur_now, "sign_after": cur_now + window}
            _append_audit(state_dir, res)
            return res

        if cur_now - float(entry["first_pass_at"]) < window:
            res = {
                "request": req_name,
                "status": "pending_veto_window",
                "first_pass_at": entry["first_pass_at"],
                "sign_after": float(entry["first_pass_at"]) + window,
            }
            return res

        sig_bytes = sign_fn(stmt_bytes)
        pub_hex = config["public_key_hex"]
        if not verify_fn(pub_hex, stmt_bytes, sig_bytes):
            return _record_reject("SIGN_VERIFY_FAILED", "self-verification of Ed25519 signature failed")

        sig_hex = sig_bytes.hex()
        signed_at = datetime.fromtimestamp(cur_now, tz=timezone.utc).isoformat()
        attestation = {
            "schema": SCHEMA,
            "request": req_name,
            "statement_sha256": stmt_sha,
            "signature_hex": sig_hex,
            "public_key_hex": pub_hex,
            "checks_passed": [
                "STATEMENT_FORMAT",
                "EVIDENCE_HASH",
                "CI_RUNS",
                "MAIN_ANCESTRY",
                "EVALUATOR_ID",
                "REPLAY",
                "VETO_WINDOW",
            ],
            "builder_run_id": req_data["builder_run_id"],
            "evaluator_run_id": req_data["evaluator_run_id"],
            "signed_at": signed_at,
        }
        outbox_dir.mkdir(parents=True, exist_ok=True)
        (outbox_dir / f"{req_name}.sig.hex").write_text(sig_hex + "\n", encoding="utf-8")
        _save_json_atomic(outbox_dir / f"{req_name}.attestation.json", attestation)
        signed_state[replay_key] = attestation
        _save_json_atomic(signed_state_path, signed_state)
        pending_state.pop(req_name, None)
        _save_json_atomic(pending_path, pending_state)
        _append_audit(state_dir, {"request": req_name, "status": "signed", "statement_sha256": stmt_sha, "ts": cur_now})
        return {"request": req_name, "status": "signed", "statement_sha256": stmt_sha, "signature_hex": sig_hex}
    except CheckRejectedError as exc:
        return _record_reject(exc.code, exc.detail)
    except NetworkDeferredError as exc:
        res = {"request": req_name, "status": "deferred", "detail": str(exc), "ts": now_fn()}
        if not dry_run:
            _append_audit(state_dir, res)
        return res


def run_once(
    config: dict[str, Any],
    *,
    fetch_json: Callable[[str], dict[str, Any]] | None = None,
    sign_bytes: Callable[[bytes], bytes] | None = None,
    verify_sig: Callable[[str, bytes, bytes], bool] | None = None,
    now: Callable[[], float] | None = None,
) -> list[dict[str, Any]]:
    inbox_dir = Path(config["inbox_dir"])
    outbox_dir = Path(config["outbox_dir"])
    results: list[dict[str, Any]] = []
    if inbox_dir.is_dir():
        for child in sorted(inbox_dir.iterdir()):
            if child.is_dir():
                results.append(
                    evaluate_request(
                        child,
                        config,
                        dry_run=False,
                        fetch_json=fetch_json,
                        sign_bytes=sign_bytes,
                        verify_sig=verify_sig,
                        now=now,
                    )
                )
    outbox_dir.mkdir(parents=True, exist_ok=True)
    lines = ["# Release Steward Status", ""]
    for item in results:
        lines.append(f"- `{item['request']}`: **{item['status']}**")
    (outbox_dir / "STATUS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Factory Release Steward")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run-once", help="Process all inbox requests once")
    p_run.add_argument("--config", required=True, help="Path to config.json")

    p_chk = sub.add_parser("check", help="Dry-run policy checks on a single request")
    p_chk.add_argument("--config", required=True, help="Path to config.json")
    p_chk.add_argument("--request", required=True, help="Path to request directory")

    args = parser.parse_args(argv)
    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    if args.cmd == "run-once":
        results = run_once(config)
        print(json.dumps(results, indent=2, sort_keys=True))
        return 0
    res = evaluate_request(Path(args.request), config, dry_run=True)
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0 if res["status"] == "checks_passed_dry_run" else 1


if __name__ == "__main__":
    raise SystemExit(main())
