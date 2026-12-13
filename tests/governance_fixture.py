"""Shared test helpers for F005 architecture reviews and Ed25519 evaluator attestations."""

from __future__ import annotations

from factory_core.architecture import CHECK_ITEMS
from factory_core.attestation import evaluation_statement
from mac_companion.evaluator_attestation import generate_keypair, sign
from mac_companion.supervisor import _canonical, configure_governance_policy

RULES_SHA256 = "c" * 64


def pin_policy(db, project_id: str, *, evaluator_id: str = "evaluator",
               key_id: str = "eval-key-1", rules_sha256: str = RULES_SHA256) -> bytes:
    """Generate an Ed25519 keypair, pin it in Supervisor, and return the raw 32-byte private key."""
    private_raw, public_raw = generate_keypair()
    configure_governance_policy(
        db,
        project_id=project_id,
        rules_sha256=rules_sha256,
        evaluators={key_id: (evaluator_id, public_raw.hex())},
    )
    return private_raw


def arch_report(role: str, reviewer_id: str, workspace_id: str, task_id: str,
                attempt: int, candidate: str, *, base: str | None = None,
                rules: str = RULES_SHA256, **overrides) -> dict:
    """Build a valid F005 architecture review report covering all six AGENTS.md items."""
    if base is None:
        base = "9" * 40 if candidate == "0" * 40 else "0" * 40
    items = {
        name: {
            "verdict": "passed",
            "reason": f"{name} verified against AGENTS.md F005",
            "evidence": [f"fixture:{role}:{name}"],
        }
        for name in CHECK_ITEMS
    }
    report = {
        "schema_version": "1",
        "role": role,
        "task_id": task_id,
        "attempt": attempt,
        "base_commit": base,
        "candidate_commit": candidate,
        "rules_sha256": rules,
        "reviewer_id": reviewer_id,
        "workspace_id": workspace_id,
        "items": items,
        "residual_violations": [],
        "uncovered": [],
    }
    report.update(overrides)
    return report


def attest(private_raw: bytes, key_id: str, *, project_id: str, task_id: str,
           attempt: int, candidate_commit: str | None, evaluator_id: str,
           evaluator_workspace_id: str, verdict: str, evidence: dict,
           rules_sha256: str = RULES_SHA256) -> dict:
    """Sign an evaluation statement using the exact canonical evidence digest expected by Supervisor."""
    _, evidence_sha256 = _canonical(evidence, limit=65_536, field="evaluation evidence")
    stmt = evaluation_statement(
        project_id=project_id,
        task_id=task_id,
        attempt=attempt,
        candidate_commit=candidate_commit,
        evaluator_id=evaluator_id,
        evaluator_workspace_id=evaluator_workspace_id,
        verdict=verdict,
        evidence_sha256=evidence_sha256,
        rules_sha256=rules_sha256,
    )
    return {"key_id": key_id, "signature": sign(private_raw, stmt).hex()}
