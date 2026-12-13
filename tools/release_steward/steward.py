"""Deterministic policy-gated Ed25519 Release Steward for governed acceptance."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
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
DEFAULT_WORKFLOW_PATH = ".github/workflows/test.yml"
DEFAULT_WORKFLOW_NAME = "Offline tests"
REQUEST_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,80}$")
TASK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,63}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
BUILDER_BRANCH_RE = re.compile(r"^validation/(?P<slug>[a-z0-9-]+)-builder$")
EVALUATOR_BRANCH_RE = re.compile(r"^validation/(?P<slug>[a-z0-9-]+)-evaluator$")
ED25519_SPKI_PREFIX = bytes.fromhex("302a300506032b6570032100")
MAX_FILE_BYTES = 1_048_576
_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_NONBLOCK = getattr(os, "O_NONBLOCK", 0)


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


def find_ed25519_openssl(preferred: str | None = None) -> str | None:
    """Locate an OpenSSL binary supporting Ed25519 rawin/genpkey."""
    candidates: list[str] = []
    for cand in (
        preferred,
        "/opt/local/bin/openssl",
        "/opt/homebrew/bin/openssl",
        "/usr/local/bin/openssl",
        shutil.which("openssl"),
    ):
        if cand and cand not in candidates:
            candidates.append(cand)
    for exe in candidates:
        p = Path(exe)
        if not p.is_file() or not os.access(str(p), os.X_OK):
            continue
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                probe_key = Path(tmpdir) / "probe.pem"
                res = subprocess.run(
                    [exe, "genpkey", "-algorithm", "Ed25519", "-out", str(probe_key)],
                    capture_output=True,
                    timeout=5,
                )
                if res.returncode == 0 and probe_key.is_file():
                    return exe
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def _assert_real_dir(path: Path, *, err_code: str = "STATEMENT_FORMAT") -> None:
    try:
        st = os.lstat(str(path))
    except OSError as exc:
        raise CheckRejectedError(err_code, f"missing directory: {path.name}") from exc
    if not stat.S_ISDIR(st.st_mode):
        raise CheckRejectedError(err_code, f"not a real directory: {path.name}")


def _read_regular_file(
    path: Path,
    max_bytes: int = MAX_FILE_BYTES,
    *,
    err_code: str = "STATEMENT_FORMAT",
) -> bytes:
    flags = os.O_RDONLY | _O_NONBLOCK | _O_NOFOLLOW
    fd: int | None = None
    try:
        fd = os.open(str(path), flags)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise CheckRejectedError(err_code, f"not a regular file: {path.name}")
        if st.st_size <= 0 or st.st_size > max_bytes:
            raise CheckRejectedError(err_code, f"file size out of bounds: {path.name}")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, max_bytes + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                raise CheckRejectedError(err_code, f"file size exceeded during read: {path.name}")
        data = b"".join(chunks)
        if len(data) == 0 or len(data) > max_bytes:
            raise CheckRejectedError(err_code, f"file size out of bounds: {path.name}")
        return data
    except CheckRejectedError:
        raise
    except OSError as exc:
        raise CheckRejectedError(err_code, f"cannot safely read {path.name}: {exc}") from exc
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def _write_bytes_atomic_nofollow(path: Path, data: bytes, *, mode: int = 0o644) -> None:
    _assert_real_dir(path.parent)
    if os.path.islink(str(path)):
        raise RuntimeError(f"refusing to write to symlink destination: {path}")
    tmp = path.parent / f".{path.name}.{os.urandom(8).hex()}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW
    fd: int | None = None
    try:
        fd = os.open(str(tmp), flags, mode)
        os.fchmod(fd, mode)
        view = memoryview(data)
        written = 0
        while written < len(view):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise OSError("short write")
            written += n
        os.fsync(fd)
        os.close(fd)
        fd = None
        if os.path.islink(str(path)):
            raise RuntimeError(f"refusing to replace symlink destination: {path}")
        os.replace(str(tmp), str(path))
    except Exception:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            if os.path.lexists(str(tmp)):
                os.unlink(str(tmp))
        except OSError:
            pass
        raise


def _parse_iso8601(ts: object) -> float:
    if not isinstance(ts, str) or not ts:
        raise CheckRejectedError("CI_RUNS", "missing timestamp in GitHub run payload")
    normalized = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    try:
        return datetime.fromisoformat(normalized).timestamp()
    except ValueError as exc:
        raise CheckRejectedError("CI_RUNS", f"invalid timestamp {ts!r}") from exc


def default_fetch_json(url: str, token_file: str | None = None) -> dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "m6-release-steward/1.0",
    }
    if token_file:
        tp = Path(token_file)
        if os.path.lexists(str(tp)):
            tok = _read_regular_file(tp, max_bytes=8192, err_code="CI_RUNS").decode("utf-8").strip()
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
    if not os.path.lexists(str(path)):
        return {}
    raw = _read_regular_file(path, max_bytes=10_000_000, err_code="STATE_ERROR")
    return json.loads(raw.decode("utf-8"))


def _save_json_atomic(path: Path, data: Any, *, mode: int = 0o644) -> None:
    raw = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _write_bytes_atomic_nofollow(path, raw, mode=mode)


def _append_audit(state_dir: Path, entry: dict[str, Any]) -> None:
    _assert_real_dir(state_dir)
    audit_path = state_dir / "audit.jsonl"
    if os.path.islink(str(audit_path)):
        raise RuntimeError(f"refusing symlink audit log: {audit_path}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | _O_NOFOLLOW
    fd: int | None = None
    try:
        fd = os.open(str(audit_path), flags, 0o600)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise RuntimeError("audit.jsonl is not a regular file")
        line = (json.dumps(entry, sort_keys=True) + "\n").encode("utf-8")
        os.write(fd, line)
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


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
    expected_wf_path = config.get("workflow_path", DEFAULT_WORKFLOW_PATH)
    expected_wf_name = config.get("workflow_name", DEFAULT_WORKFLOW_NAME)
    allowed_wf_shas = set(config.get("allowed_workflow_blob_shas", []))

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
        if run_data.get("path") != expected_wf_path or run_data.get("name") != expected_wf_name:
            raise CheckRejectedError(
                "CI_RUNS",
                f"{role} run {run_id} workflow mismatch: path={run_data.get('path')!r}, name={run_data.get('name')!r}",
            )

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

    main_wf = fetch_json(f"https://api.github.com/repos/{repo}/contents/{expected_wf_path}?ref=main")
    cand_wf = fetch_json(f"https://api.github.com/repos/{repo}/contents/{expected_wf_path}?ref={candidate}")
    if (
        main_wf.get("type") != "file"
        or cand_wf.get("type") != "file"
        or not isinstance(main_wf.get("sha"), str)
        or not main_wf.get("sha")
        or not isinstance(cand_wf.get("sha"), str)
        or not cand_wf.get("sha")
    ):
        raise CheckRejectedError("CI_RUNS", "invalid workflow file metadata from GitHub contents API")
    if cand_wf["sha"] != main_wf["sha"] and cand_wf["sha"] not in allowed_wf_shas:
        raise CheckRejectedError("CI_RUNS", "candidate CI workflow blob differs from main and is not allowlisted")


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


def _check_veto(veto_dir: Path, request_name: str, stmt: dict[str, Any], stmt_sha: str) -> None:
    _assert_real_dir(veto_dir, err_code="VETOED")
    keys = (
        "ALL",
        request_name,
        stmt["task_id"],
        f"{stmt['task_id']}--{stmt['attempt']}",
        stmt["candidate_commit"],
        stmt_sha,
    )
    for key in keys:
        if os.path.lexists(str(veto_dir / key)):
            raise CheckRejectedError("VETOED", f"veto marker {key!r} present for {request_name}")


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
    openssl_path = config.get("openssl_path") or find_ed25519_openssl() or "/opt/local/bin/openssl"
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
            _save_json_atomic(outbox_dir / f"{req_name}.rejected.json", payload, mode=0o644)
            _append_audit(state_dir, payload)
        return payload

    if not REQUEST_NAME_RE.fullmatch(req_name):
        return _record_reject("STATEMENT_FORMAT", "invalid request directory name")
    try:
        _assert_real_dir(request_dir)
    except CheckRejectedError as exc:
        return _record_reject(exc.code, exc.detail)

    try:
        stmt_bytes = _read_regular_file(request_dir / "statement.bin", err_code="STATEMENT_FORMAT")
        ev_bytes = _read_regular_file(request_dir / "evidence.json", err_code="EVIDENCE_HASH")
        req_bytes = _read_regular_file(request_dir / "request.json", err_code="CI_RUNS")
        try:
            req_data = json.loads(req_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CheckRejectedError("CI_RUNS", "request.json is not valid UTF-8 JSON") from exc

        stmt = _validate_statement(stmt_bytes, config)
        _validate_evidence(ev_bytes, stmt)
        _validate_evaluator_id(stmt, config)
        _validate_ci_runs(req_data, stmt, config, fetch_fn)
        _validate_main_ancestry(stmt, config, fetch_fn)
        stmt_sha = hashlib.sha256(stmt_bytes).hexdigest()
        _check_veto(veto_dir, req_name, stmt, stmt_sha)

        replay_key = f"{stmt['project_id']}/{stmt['task_id']}/{stmt['attempt']}"
        signed_state_path = state_dir / "signed.json"
        signed_state = _load_json_state(signed_state_path)
        if replay_key in signed_state:
            existing = signed_state[replay_key]
            if existing.get("statement_sha256") != stmt_sha:
                raise CheckRejectedError("REPLAY_CONFLICT", f"conflicting statement for {replay_key}")
            if not dry_run:
                _write_bytes_atomic_nofollow(
                    outbox_dir / f"{req_name}.sig.hex",
                    (existing["signature_hex"] + "\n").encode("utf-8"),
                    mode=0o644,
                )
                _save_json_atomic(outbox_dir / f"{req_name}.attestation.json", existing, mode=0o644)
            return {"request": req_name, "status": "signed_idempotent", "statement_sha256": stmt_sha}

        if dry_run:
            return {"request": req_name, "status": "checks_passed_dry_run", "statement_sha256": stmt_sha}

        _assert_real_dir(state_dir, err_code="STATE_ERROR")
        _assert_real_dir(outbox_dir, err_code="STATE_ERROR")
        pending_path = state_dir / "pending.json"
        pending_state = _load_json_state(pending_path)
        cur_now = now_fn()
        window = int(config.get("veto_window_seconds", 1800))
        entry = pending_state.get(req_name)
        if not entry or entry.get("statement_sha256") != stmt_sha:
            pending_state[req_name] = {"statement_sha256": stmt_sha, "first_pass_at": cur_now}
            _save_json_atomic(pending_path, pending_state, mode=0o600)
            res = {"request": req_name, "status": "pending_veto_window", "first_pass_at": cur_now, "sign_after": cur_now + window}
            _append_audit(state_dir, res)
            return res

        if cur_now - float(entry["first_pass_at"]) < window:
            return {
                "request": req_name,
                "status": "pending_veto_window",
                "first_pass_at": entry["first_pass_at"],
                "sign_after": float(entry["first_pass_at"]) + window,
            }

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
        _write_bytes_atomic_nofollow(
            outbox_dir / f"{req_name}.sig.hex",
            (sig_hex + "\n").encode("utf-8"),
            mode=0o644,
        )
        _save_json_atomic(outbox_dir / f"{req_name}.attestation.json", attestation, mode=0o644)
        signed_state[replay_key] = attestation
        _save_json_atomic(signed_state_path, signed_state, mode=0o600)
        pending_state.pop(req_name, None)
        _save_json_atomic(pending_path, pending_state, mode=0o600)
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
    _assert_real_dir(inbox_dir)
    _assert_real_dir(outbox_dir)
    results: list[dict[str, Any]] = []
    for child in sorted(inbox_dir.iterdir()):
        if not os.path.islink(str(child)) and child.is_dir():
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
    lines = ["# Release Steward Status", ""]
    for item in results:
        lines.append(f"- `{item['request']}`: **{item['status']}**")
    _write_bytes_atomic_nofollow(
        outbox_dir / "STATUS.md",
        ("\n".join(lines) + "\n").encode("utf-8"),
        mode=0o644,
    )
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
    cfg_bytes = _read_regular_file(Path(args.config), max_bytes=MAX_FILE_BYTES, err_code="CONFIG_ERROR")
    config = json.loads(cfg_bytes.decode("utf-8"))
    if args.cmd == "run-once":
        results = run_once(config)
        print(json.dumps(results, indent=2, sort_keys=True))
        return 0
    res = evaluate_request(Path(args.request), config, dry_run=True)
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0 if res["status"] == "checks_passed_dry_run" else 1


if __name__ == "__main__":
    raise SystemExit(main())
