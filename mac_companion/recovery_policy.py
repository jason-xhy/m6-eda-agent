"""F007: pure recovery decisions; no execution, persistence or authority grants."""
from __future__ import annotations

import argparse
import json

SCHEMA_VERSION = "1"
MAX_ATTEMPTS = 3
FAULTS = ("syntax_error", "validation_error", "transient_read", "confirmed_non_delivery",
          "ambiguous_delivery", "verification_failure", "auth_required", "permission_denied",
          "quota_exhausted", "approval_required", "unexpected_error")
EFFECTS = ("not_started", "confirmed_no_effect", "unknown", "effect_observed")


def decide(fault: str, effect: str, attempts: int) -> dict:
    """Classify trusted observations. Unknown effects take priority over retry."""
    if fault not in FAULTS or effect not in EFFECTS:
        raise ValueError("invalid fault or effect")
    if type(attempts) is not int or not 1 <= attempts <= MAX_ATTEMPTS:
        raise ValueError("invalid attempt count")

    action = "review_required"
    delay = None
    if effect == "unknown" or fault == "ambiguous_delivery":
        action = "reconcile_before_retry"
    elif effect == "effect_observed":
        action = "verify_existing_effect"
    elif fault in ("auth_required", "permission_denied", "quota_exhausted", "approval_required"):
        action = "wait_for_authorization"
    elif attempts == MAX_ATTEMPTS:
        action = "retry_budget_exhausted"
    elif fault in ("syntax_error", "validation_error"):
        action = "repair_candidate"
    elif fault in ("transient_read", "confirmed_non_delivery"):
        action = "bounded_retry"
        delay = 30 * 2 ** (attempts - 1)
    elif fault == "verification_failure":
        action = "review_failed_verification"

    return {"schema_version": SCHEMA_VERSION, "fault": fault, "effect": effect,
            "attempts": attempts, "max_attempts": MAX_ATTEMPTS, "action": action,
            "retry_after_seconds": delay, "requires_fresh_tests": action == "repair_candidate",
            "execution_authorized": False}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fault", choices=FAULTS, required=True)
    parser.add_argument("--effect", choices=EFFECTS, required=True)
    parser.add_argument("--attempts", type=int, required=True)
    args = parser.parse_args()
    try:
        result = decide(args.fault, args.effect, args.attempts)
    except ValueError:
        parser.error("invalid recovery observation")
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
