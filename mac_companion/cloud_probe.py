"""One-shot pinned task execution used by the foreground Daemon A poller.

The operator may also supply an immutable task commit and SHA-256 out of band
for a single diagnostic run. Persistent polling lives in mac_companion.daemon.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

from mac_companion.protocol import parse_task, TaskError, TASK_ID, SHA
from mac_companion.runner import (
    _atomic_json, _claim_task, _mark_task_executed, _mark_task_published,
    _read_executed_claim, _reserve_publication, _sha,
)
from mac_companion.tools import bridge_flags, bridge_health, run_readonly_operation

REPO = "jason-xhy/m6-eda-agent-control"
ACTOR = "jason-xhy"
BRANCH = "main"
HEX64 = re.compile(r"[0-9a-f]{64}")
ALLOWED_OPERATIONS = {"eda.doctor", "eda.invoke_help", "eda.functions_help", "eda.doc_api"}


class ProbeError(RuntimeError):
    pass


_RETRYABLE_HTTP = {408, 425, 429, 500, 502, 503, 504}
_RETRYABLE_NETWORK = (
    "connection reset", "connection refused", "connection timed out",
    "operation timed out", "temporary failure", "network is unreachable",
    "no such host", "unexpected eof", "tls handshake timeout",
)


def _retryable_github_error(stderr: str) -> bool:
    message = (stderr or "").lower()
    import re
    codes = [int(value) for value in re.findall(r"http\s+(\d{3})", message)]
    if codes:
        return any(code in _RETRYABLE_HTTP for code in codes)
    if "rate limit exceeded" in message:
        return True
    return any(fragment in message for fragment in _RETRYABLE_NETWORK)


def github(method: str, endpoint: str, body: dict | None = None):
    """Use bounded retries for idempotent GET only; writes are reconciled by caller."""
    gh = shutil.which("gh")
    if not gh or not Path(gh).is_absolute():
        raise ProbeError("GitHub CLI unavailable")
    args = [gh, "api", "--hostname", "github.com", "--method", method, endpoint]
    if body is not None:
        args += ["--input", "-"]
    safe_env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "LC_ALL") if key in os.environ}
    safe_env.update({"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1"})
    attempts = 3 if method.upper() == "GET" else 1
    for attempt in range(attempts):
        try:
            result = subprocess.run(
                args, input=json.dumps(body) if body is not None else None,
                capture_output=True, text=True, check=False, timeout=30, shell=False,
                cwd="/", env=safe_env,
            )
        except subprocess.TimeoutExpired as exc:
            if method.upper() == "GET" and attempt + 1 < attempts:
                time.sleep(min(2 ** attempt, 4))
                continue
            raise ProbeError("GitHub request timed out; delivery outcome may require reconciliation") from exc
        if result.returncode == 0:
            try:
                return json.loads(result.stdout)
            except (ValueError, TypeError) as exc:
                raise ProbeError("GitHub response was not JSON") from exc
        if method.upper() == "GET" and attempt + 1 < attempts and _retryable_github_error(result.stderr):
            time.sleep(min(2 ** attempt, 4))
            continue
        raise ProbeError("GitHub request failed; inspect local authentication and repository access")
    raise ProbeError("GitHub request exhausted retry budget")


def verify_control(github_call=github):
    user = github_call("GET", "user")
    repo = github_call("GET", f"repos/{REPO}")
    if not isinstance(user, dict) or user.get("login") != ACTOR:
        raise ProbeError("unexpected GitHub identity")
    if not isinstance(repo, dict) or repo.get("private") is not True or repo.get("full_name") != REPO:
        raise ProbeError("control repository must be the pinned private repository")


def read_approved_task(task_id: str, commit: str, digest: str, github_call=github):
    if not TASK_ID.fullmatch(task_id) or not SHA.fullmatch(commit) or not HEX64.fullmatch(digest):
        raise ProbeError("invalid locally approved task pin")
    verify_control(github_call)
    path = f"inbox/a/{task_id}.json"
    metadata = github_call("GET", f"repos/{REPO}/contents/{path}?ref={commit}")
    if (not isinstance(metadata, dict) or metadata.get("type") != "file"
            or metadata.get("path") != path or metadata.get("encoding") != "base64"
            or type(metadata.get("size")) is not int or not 0 < metadata["size"] <= 16384):
        raise ProbeError("invalid task file metadata")
    try:
        raw = base64.b64decode("".join(metadata["content"].split()), validate=True)
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ProbeError("invalid task encoding") from exc
    if len(raw) != metadata["size"] or hashlib.sha256(raw).hexdigest() != digest:
        raise ProbeError("task digest mismatch")
    try:
        task, actual = parse_task(raw)
    except TaskError as exc:
        raise ProbeError("task manifest rejected by local protocol") from exc
    if task["task_id"] != task_id or task["operation"] not in ALLOWED_OPERATIONS:
        raise ProbeError("task operation is not allowlisted for read-only discovery")
    source = github_call("GET", f"repos/{REPO}/commits/{commit}")
    if not isinstance(source, dict) or source.get("sha") != commit:
        raise ProbeError("task commit mismatch")
    author = source.get("author") or {}
    committer = source.get("committer") or {}
    if author.get("login") != ACTOR or committer.get("login") != ACTOR:
        raise ProbeError("task commit is not authored and committed by the trusted actor")
    parents = source.get("parents")
    if not isinstance(parents, list) or len(parents) != 1 or not isinstance(parents[0], dict):
        raise ProbeError("task commit must have one parent")
    if task["requested_by_commit"] != parents[0].get("sha"):
        raise ProbeError("task parent mismatch")
    return task, actual


def safe_result(task_id: str, commit: str, digest: str, result: dict, operation: str = "eda.doctor") -> dict:
    status = result.get("status")
    if status not in ("success", "command_failed", "unavailable", "timeout"):
        status = "local_error"
    code = result.get("exit_code")
    data = {
        "schema_version": "1", "task_id": task_id, "task_commit": commit,
        "task_digest": digest, "operation": operation,
        "execution_status": status, "exit_code": code if type(code) is int else None,
        **bridge_flags(result), "bridge_health": bridge_health(result),
        "stdout_sha256": None, "stderr_sha256": None,
        "elapsed_ms": None, "timeout_seconds": None, "ssh_session": None,
    }
    for key in ("stdout_sha256", "stderr_sha256"):
        value = result.get(key)
        if isinstance(value, str) and HEX64.fullmatch(value):
            data[key] = value
    for key, low, high in (("elapsed_ms", 0, 86_400_000), ("timeout_seconds", 1, 30)):
        value = result.get(key)
        if type(value) is int and low <= value <= high:
            data[key] = value
    if type(result.get("ssh_session")) is bool:
        data["ssh_session"] = result["ssh_session"]
    # CLI help and API reference output is public documentation, but still bounded and redacted.
    if operation in {"eda.invoke_help", "eda.functions_help", "eda.doc_api"}:
        stdout = result.get("stdout_redacted")
        stderr = result.get("stderr_redacted")
        if isinstance(stdout, str):
            data["output_redacted"] = stdout[:12_000]
        if isinstance(stderr, str) and stderr:
            data["error_output_redacted"] = stderr[:2_000]
    return data


def _load_executed_result(state: Path, claim: dict, task_id: str,
                          task_digest: str) -> tuple[dict, bytes]:
    """Validate and return exactly the bytes that will be published."""
    root = state.resolve()
    if not isinstance(claim.get("result_path"), str):
        raise ProbeError("missing local executed result path")
    path = Path(claim["result_path"])
    expected = root / f"{task_id}.json"
    if (not path.is_absolute() or path.name != f"{task_id}.json"
            or path.parent.resolve() != root or path.is_symlink()
            or path.resolve() != expected or not path.is_file()):
        raise ProbeError("local executed result path is not the expected regular file")
    with path.open("rb") as stream:
        raw = stream.read(131_073)
    if len(raw) > 131_072 or _sha(raw) != claim["result_sha256"]:
        raise ProbeError("local executed result digest or size mismatch")
    try:
        result = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise ProbeError("local executed result is invalid JSON") from exc
    if (not isinstance(result, dict) or result.get("schema_version") != "1"
            or result.get("task_id") != task_id
            or result.get("task_digest") != task_digest
            or not isinstance(result.get("task_commit"), str)
            or not SHA.fullmatch(result["task_commit"])
            or result.get("operation") not in ALLOWED_OPERATIONS):
        raise ProbeError("local executed result does not match task")
    return result, raw


def _publish_result(task_id: str, payload: bytes, github_call=github) -> None:
    path = f"outbox/a/{task_id}.json"
    content = base64.b64encode(payload).decode()
    body = {
        "message": f"record approved read-only EDA task {task_id}",
        "content": content,
        "branch": BRANCH,
    }
    try:
        response = github_call("PUT", f"repos/{REPO}/contents/{path}", body)
        if not isinstance(response, dict) or not isinstance(response.get("commit"), dict):
            raise ProbeError("result upload acknowledgement missing")
        return
    except ProbeError:
        _confirm_result(task_id, payload, github_call)


def _confirm_result(task_id: str, payload: bytes, github_call) -> None:
    path = f"outbox/a/{task_id}.json"
    existing = github_call(
        "GET", f"repos/{REPO}/contents/{path}?ref={quote(BRANCH, safe='')}"
    )
    try:
        existing_raw = base64.b64decode("".join(existing["content"].split()), validate=True)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise ProbeError("existing outbox result cannot be verified") from exc
    if existing_raw != payload:
        raise ProbeError("outbox already contains a conflicting result")


def recover_executed_result(state: Path, task_id: str, *,
                            github_call=github, expected_commit: str | None = None,
                            expected_digest: str | None = None) -> dict | None:
    """Republish a locally recorded result; never fetch or execute a new task.

    Expiry governs new execution, not delivery of evidence already saved.
    The pinned private outbox and actor are still verified on every publication.
    """
    if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
        raise ProbeError("invalid recovery task ID")
    ledger = state / "ledger.sqlite3"
    claim = _read_executed_claim(ledger, task_id)
    if claim is None:
        return None
    digest = claim["task_digest"]
    if not isinstance(digest, str) or not HEX64.fullmatch(digest):
        raise ProbeError("invalid local task digest")
    if expected_digest is not None and digest != expected_digest:
        raise ProbeError("recovery task digest mismatch")
    result, raw = _load_executed_result(state, claim, task_id, digest)
    if expected_commit is not None and result["task_commit"] != expected_commit:
        raise ProbeError("recovery task commit mismatch")
    verify_control(github_call)
    if _reserve_publication(ledger, task_id):
        _publish_result(task_id, raw, github_call)
    else:
        _confirm_result(task_id, raw, github_call)
    _mark_task_published(ledger, task_id)
    return result


def run_once(task_id: str, commit: str, digest: str, state: Path,
             *, github_call=github, run=run_readonly_operation):
    if (not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id)
            or not isinstance(commit, str) or not SHA.fullmatch(commit)
            or not isinstance(digest, str) or not HEX64.fullmatch(digest)):
        raise ProbeError("invalid locally approved task pin")
    existing = recover_executed_result(
        state, task_id, github_call=github_call,
        expected_commit=commit, expected_digest=digest,
    )
    if existing is not None:
        return existing
    task, actual = read_approved_task(task_id, commit, digest, github_call)
    state = state.resolve()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    ledger = state / "ledger.sqlite3"
    claim = _claim_task(ledger, task_id, actual)
    if claim["status"] == "executed":
        result = recover_executed_result(
            state, task_id, github_call=github_call,
            expected_commit=commit, expected_digest=actual,
        )
        if result is None:
            raise ProbeError("execution record changed during recovery")
        return result
    local = state / f"{task_id}.json"
    try:
        result = run(task["operation"], task["parameters"])
    except OSError:
        result = {"status": "local_error"}
    safe = safe_result(task_id, commit, digest, result, task["operation"])
    _atomic_json(local, safe)
    raw_result = local.read_bytes()
    _mark_task_executed(ledger, task_id, local, _sha(raw_result))
    published = recover_executed_result(
        state, task_id, github_call=github_call,
        expected_commit=commit, expected_digest=actual,
    )
    if published is None:
        raise ProbeError("execution record unavailable for publication")
    return published


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--sha256", required=True)
    args = parser.parse_args()
    # The local user supplies the pin; there is no polling or automatic update.
    state = Path.home() / "Library" / "Application Support" / "M6 EDA Agent" / "cloud-probe"
    try:
        result = run_once(args.task_id, args.commit, args.sha256, state)
    except (ProbeError, TaskError, OSError, subprocess.TimeoutExpired) as exc:
        # Do not echo remote content or credential-related error text.
        print(json.dumps({"status": "blocked", "error_type": type(exc).__name__,
                          "note": "Check local state and private outbox before retrying; do not reset ledger."}))
        return 2
    print(json.dumps({"status": "published", "result": result}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
