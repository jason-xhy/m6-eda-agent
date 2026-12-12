"""Ed25519 attestation signing and verification for independent evaluation verdicts.

Key custody determines independence. A private key readable by the Builder's OS
account provides no independence.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from factory_core.attestation import evaluation_statement


class AttestationError(ValueError):
    """Raised when evaluator attestation key material or signature validation fails."""


def verify(public_key: bytes, statement: bytes, signature: bytes) -> None:
    """Verify Ed25519 signature over canonical statement bytes."""
    if not isinstance(public_key, bytes) or len(public_key) != 32:
        raise AttestationError("invalid pinned Ed25519 public key")
    if not isinstance(signature, bytes) or len(signature) != 64:
        raise AttestationError("invalid Ed25519 signature length")
    if not isinstance(statement, bytes):
        raise AttestationError("statement must be bytes")
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:
        raise AttestationError("cryptography package required for evaluator attestation verification") from exc
    try:
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, statement)
    except Exception as exc:
        raise AttestationError("evaluator attestation signature verification failed") from exc


def generate_keypair() -> tuple[bytes, bytes]:
    """Generate a fresh raw Ed25519 (private_bytes_32, public_bytes_32) pair."""
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat
    except ImportError as exc:
        raise AttestationError("cryptography package required for key generation") from exc
    key = Ed25519PrivateKey.generate()
    private_raw = key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    public_raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return private_raw, public_raw


def sign(private_raw: bytes, statement: bytes) -> bytes:
    """Sign canonical statement bytes with a 32-byte raw Ed25519 private key."""
    if not isinstance(private_raw, bytes) or len(private_raw) != 32:
        raise AttestationError("invalid Ed25519 private key")
    if not isinstance(statement, bytes):
        raise AttestationError("statement must be bytes")
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except ImportError as exc:
        raise AttestationError("cryptography package required for signing") from exc
    return Ed25519PrivateKey.from_private_bytes(private_raw).sign(statement)


def _cmd_keygen(args: argparse.Namespace) -> int:
    private_raw, public_raw = generate_keypair()
    out_path = Path(args.private_out)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(out_path, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(private_raw.hex() + "\n")
    except BaseException:
        try:
            os.unlink(out_path)
        except OSError:
            pass
        raise
    print(json.dumps({"public_key": public_raw.hex()}))
    return 0


def _cmd_statement(args: argparse.Namespace) -> int:
    from mac_companion.supervisor import _canonical

    evidence = json.loads(Path(args.evidence_file).read_text(encoding="utf-8"))
    _, evidence_sha256 = _canonical(evidence, limit=65_536, field="evaluation evidence")
    stmt = evaluation_statement(
        project_id=args.project_id,
        task_id=args.task_id,
        attempt=args.attempt,
        candidate_commit=args.candidate_commit,
        evaluator_id=args.evaluator_id,
        evaluator_workspace_id=args.evaluator_workspace_id,
        verdict=args.verdict,
        evidence_sha256=evidence_sha256,
        rules_sha256=args.rules_sha256,
    )
    sys.stdout.buffer.write(stmt)
    return 0


def _cmd_sign(args: argparse.Namespace) -> int:
    private_hex = Path(args.private).read_text(encoding="utf-8").strip()
    if len(private_hex) != 64:
        raise AttestationError("invalid Ed25519 private key hex")
    private_raw = bytes.fromhex(private_hex)
    statement = Path(args.statement_file).read_bytes()
    sig = sign(private_raw, statement)
    print(sig.hex())
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mac_companion.evaluator_attestation")
    sub = parser.add_subparsers(dest="command", required=True)

    p_kg = sub.add_parser("keygen")
    p_kg.add_argument("--private-out", required=True)
    p_kg.set_defaults(func=_cmd_keygen)

    p_st = sub.add_parser("statement")
    p_st.add_argument("--project-id", required=True)
    p_st.add_argument("--task-id", required=True)
    p_st.add_argument("--attempt", type=int, required=True)
    p_st.add_argument("--candidate-commit", default=None)
    p_st.add_argument("--evaluator-id", required=True)
    p_st.add_argument("--evaluator-workspace-id", required=True)
    p_st.add_argument("--verdict", required=True)
    p_st.add_argument("--evidence-file", required=True)
    p_st.add_argument("--rules-sha256", required=True)
    p_st.set_defaults(func=_cmd_statement)

    p_sg = sub.add_parser("sign")
    p_sg.add_argument("--private", required=True)
    p_sg.add_argument("--statement-file", required=True)
    p_sg.set_defaults(func=_cmd_sign)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
