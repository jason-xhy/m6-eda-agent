"""Helper CLI to stage steward requests and format verified PR attestation bodies."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.release_steward.steward import (  # noqa: E402
    REQUEST_NAME_RE,
    _assert_real_dir,
    _read_regular_file,
    _write_bytes_atomic_nofollow,
    evaluate_request,
    find_ed25519_openssl,
    verify_ed25519_signature,
)
from tools.release_steward.verify_pr_attestation import ENVELOPE_SCHEMA  # noqa: E402

DEFAULT_STEWARD_ROOT = Path("/Library/Application Support/FactoryReleaseSteward")


def cmd_stage(args: argparse.Namespace) -> int:
    req_name = args.request_name
    if not REQUEST_NAME_RE.fullmatch(req_name):
        raise ValueError(f"invalid request_name: {req_name!r}")
    inbox_dir = Path(args.inbox_dir)
    _assert_real_dir(inbox_dir)

    stmt_bytes = _read_regular_file(Path(args.statement))
    ev_bytes = _read_regular_file(Path(args.evidence))
    req_bytes = _read_regular_file(Path(args.request_json))

    dest_dir = inbox_dir / req_name
    if os.path.islink(str(dest_dir)):
        raise ValueError(f"refusing symlink destination dir: {dest_dir}")
    if not dest_dir.exists():
        dest_dir.mkdir(mode=0o755)
    os.chmod(str(dest_dir), 0o755)

    _write_bytes_atomic_nofollow(dest_dir / "statement.bin", stmt_bytes, mode=0o644)
    _write_bytes_atomic_nofollow(dest_dir / "evidence.json", ev_bytes, mode=0o644)
    _write_bytes_atomic_nofollow(dest_dir / "request.json", req_bytes, mode=0o644)

    if args.config:
        cfg = json.loads(_read_regular_file(Path(args.config)).decode("utf-8"))
        dry = evaluate_request(dest_dir, cfg, dry_run=True)
        if dry.get("status") != "checks_passed_dry_run":
            print(json.dumps(dry, indent=2, sort_keys=True), file=sys.stderr)
            return 1
    print(json.dumps({"status": "staged", "request_dir": str(dest_dir)}, indent=2, sort_keys=True))
    return 0


def cmd_format_pr_body(args: argparse.Namespace) -> int:
    stmt_bytes = _read_regular_file(Path(args.statement))
    stmt = json.loads(stmt_bytes.decode("utf-8"))
    att = json.loads(_read_regular_file(Path(args.attestation)).decode("utf-8"))
    req_meta = json.loads(_read_regular_file(Path(args.request_json)).decode("utf-8"))

    stmt_sha = hashlib.sha256(stmt_bytes).hexdigest()
    if att.get("statement_sha256") != stmt_sha:
        raise ValueError("attestation statement_sha256 mismatch")

    openssl_path = args.openssl_path or find_ed25519_openssl()
    if not openssl_path:
        raise RuntimeError("no Ed25519-capable OpenSSL binary found")
    sig_hex = att["signature_hex"]
    pub_hex = att["public_key_hex"]
    if not verify_ed25519_signature(pub_hex, stmt_bytes, bytes.fromhex(sig_hex), openssl_path=openssl_path):
        raise ValueError("Ed25519 signature verification failed")

    envelope = {
        "schema": ENVELOPE_SCHEMA,
        "statement": stmt,
        "signature_hex": sig_hex,
        "builder_run_id": req_meta["builder_run_id"],
        "evaluator_run_id": req_meta["evaluator_run_id"],
        "builder_branch": req_meta["builder_branch"],
        "evaluator_branch": req_meta["evaluator_branch"],
    }
    body = (
        f"Governed PR for `{stmt['task_id']}` (attempt {stmt['attempt']}, commit `{stmt['candidate_commit']}`).\n\n"
        "```json\n"
        + json.dumps(envelope, indent=2, sort_keys=True)
        + "\n```\n"
    )
    if args.output:
        _write_bytes_atomic_nofollow(Path(args.output), body.encode("utf-8"), mode=0o644)
    else:
        sys.stdout.write(body)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Release Steward submission & PR body helper")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_stage = sub.add_parser("stage", help="Stage statement/evidence/request into steward inbox")
    p_stage.add_argument("--request-name", required=True)
    p_stage.add_argument("--statement", required=True)
    p_stage.add_argument("--evidence", required=True)
    p_stage.add_argument("--request-json", required=True)
    p_stage.add_argument("--inbox-dir", default=str(DEFAULT_STEWARD_ROOT / "inbox"))
    p_stage.add_argument("--config", default="")

    p_fmt = sub.add_parser("format-pr-body", help="Format signed attestation PR body")
    p_fmt.add_argument("--statement", required=True)
    p_fmt.add_argument("--attestation", required=True)
    p_fmt.add_argument("--request-json", required=True)
    p_fmt.add_argument("--output", default="")
    p_fmt.add_argument("--openssl-path", default="")

    args = parser.parse_args(argv)
    if args.cmd == "stage":
        return cmd_stage(args)
    return cmd_format_pr_body(args)


if __name__ == "__main__":
    raise SystemExit(main())
