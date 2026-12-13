"""GitHub App installation token minter and atomic CAS PR merger."""
from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.release_steward.steward import find_ed25519_openssl  # noqa: E402
from tools.release_steward.verify_pr_attestation import (  # noqa: E402
    AttestationRejectedError,
    EXPECTED_PROJECT_ID,
    PINNED_PUBLIC_KEY_HEX,
    verify_pr_attestation,
)

_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def create_app_jwt(
    app_id: str,
    private_key_pem: str,
    *,
    now: Callable[[], float] | None = None,
    openssl_path: str | None = None,
) -> str:
    """Mint an RS256 GitHub App JWT using openssl dgst -sha256 -sign."""
    exe = openssl_path or find_ed25519_openssl() or "openssl"
    cur = int((now or time.time)())
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload = _b64url(
        json.dumps({"iat": cur - 60, "exp": cur + 540, "iss": str(app_id)}, separators=(",", ":")).encode("utf-8")
    )
    signing_input = f"{header}.{payload}".encode("ascii")

    with tempfile.TemporaryDirectory(prefix="gh_app_jwt_") as tmpdir:
        os.chmod(tmpdir, 0o700)
        key_path = Path(tmpdir) / "app.pem"
        fd = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, private_key_pem.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            res = subprocess.run(
                [exe, "dgst", "-sha256", "-sign", str(key_path)],
                input=signing_input,
                capture_output=True,
            )
            if res.returncode != 0:
                raise RuntimeError(f"openssl RS256 sign failed: {res.stderr.decode('utf-8', errors='replace')}")
            return f"{header}.{payload}.{_b64url(res.stdout)}"
        finally:
            try:
                key_path.unlink()
            except OSError:
                pass


def default_github_request(
    method: str,
    url: str,
    *,
    token: str | None = None,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "m6-release-steward-merger/1.0",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    raw_body: bytes | None = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        raw_body = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=raw_body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            text = resp.read().decode("utf-8")
            return json.loads(text) if text else {}
    except urllib.error.HTTPError as exc:
        err_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub {method} {url} failed ({exc.code}): {err_text}") from exc


def auto_merge_pr(
    *,
    app_id: str,
    private_key_pem: str,
    pr_number: int,
    pr_body: str,
    pr_head_sha: str,
    pr_head_ref: str,
    pr_head_repo: str,
    pr_base_ref: str,
    github_repo: str,
    repo_root: Path | None = None,
    pinned_public_key_hex: str = PINNED_PUBLIC_KEY_HEX,
    expected_project_id: str = EXPECTED_PROJECT_ID,
    github_request: Callable[..., dict[str, Any]] | None = None,
    verify_sig: Callable[[str, bytes, bytes], bool] | None = None,
    now: Callable[[], float] | None = None,
    openssl_path: str | None = None,
) -> dict[str, Any]:
    req_fn = github_request or default_github_request
    jwt_token = create_app_jwt(app_id, private_key_pem, now=now, openssl_path=openssl_path)
    inst = req_fn("GET", f"https://api.github.com/repos/{github_repo}/installation", token=jwt_token)
    inst_id = inst["id"]
    repo_short = github_repo.split("/", 1)[1]
    tok_resp = req_fn(
        "POST",
        f"https://api.github.com/app/installations/{inst_id}/access_tokens",
        token=jwt_token,
        body={"repositories": [repo_short], "permissions": {"contents": "write", "pull_requests": "write"}},
    )
    inst_token = tok_resp["token"]

    # Defense in depth: re-run full PR attestation verification before merging
    verified = verify_pr_attestation(
        pr_body=pr_body,
        pr_head_sha=pr_head_sha,
        pr_head_ref=pr_head_ref,
        pr_head_repo=pr_head_repo,
        pr_base_ref=pr_base_ref,
        github_repo=github_repo,
        repo_root=repo_root,
        pinned_public_key_hex=pinned_public_key_hex,
        expected_project_id=expected_project_id,
        fetch_json=lambda url: req_fn("GET", url, token=inst_token),
        verify_sig=verify_sig,
    )

    pr_info = req_fn("GET", f"https://api.github.com/repos/{github_repo}/pulls/{pr_number}", token=inst_token)
    if pr_info.get("state") != "open" or pr_info.get("draft") is not False:
        raise AttestationRejectedError("PR_METADATA", "PR must be open and non-draft")
    if pr_info.get("base", {}).get("ref") != "main":
        raise AttestationRejectedError("PR_METADATA", "PR base must be main")
    head = pr_info.get("head", {})
    if (
        head.get("repo", {}).get("full_name") != github_repo
        or head.get("sha") != pr_head_sha
        or head.get("ref") != pr_head_ref
    ):
        raise AttestationRejectedError("PR_METADATA", "live PR head does not match verified event")

    merge_resp = req_fn(
        "PUT",
        f"https://api.github.com/repos/{github_repo}/pulls/{pr_number}/merge",
        token=inst_token,
        body={
            "sha": pr_head_sha,
            "merge_method": "merge",
            "commit_title": f"Auto-merge governed PR #{pr_number} ({verified['task_id']}@{verified['attempt']}, {pr_head_sha[:7]})",
        },
    )
    return {"status": "merged", "pr_number": pr_number, "merge": merge_resp, "verified": verified}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Merge verified governed PR via GitHub App")
    parser.add_argument("--repo-root", default=str(_REPO_ROOT))
    args = parser.parse_args(argv)
    app_id = os.environ.get("APP_ID", "").strip()
    priv_key = os.environ.get("APP_PRIVATE_KEY", "").strip()
    if not app_id or not priv_key:
        print(json.dumps({"status": "skipped", "reason": "APP_ID or APP_PRIVATE_KEY not configured"}))
        return 0
    res = auto_merge_pr(
        app_id=app_id,
        private_key_pem=priv_key,
        pr_number=int(os.environ["PR_NUMBER"]),
        pr_body=os.environ.get("PR_BODY", ""),
        pr_head_sha=os.environ.get("PR_HEAD_SHA", ""),
        pr_head_ref=os.environ.get("PR_HEAD_REF", ""),
        pr_head_repo=os.environ.get("PR_HEAD_REPO", ""),
        pr_base_ref=os.environ.get("PR_BASE_REF", ""),
        github_repo=os.environ.get("GITHUB_REPO", ""),
        repo_root=Path(args.repo_root),
    )
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
