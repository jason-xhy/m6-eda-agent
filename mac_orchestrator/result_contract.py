"""Shared D004 evidence fields, independent of adapters and persistence."""
import re
from dataclasses import dataclass

from mac_orchestrator.receipt_scope import HEX as DIGEST, digest, observation, validate_calls

SESSION_REF = re.compile(r"^[A-Za-z0-9_.:-]{1,256}$")

NATIVE_PROOF_VERSION = "2"
EQUIVALENT_PROOF_VERSION = "3"


def native_request_digest(session_ref: str, user_message_id: str, exchange_id: str) -> str:
    """Synthetic contract for independently observed native identifiers."""
    return digest(["d004-native-request-v1", session_ref, user_message_id, exchange_id])


@dataclass(frozen=True)
class CompleteChatObservation:
    """Output of a trusted whole-turn reader after verifying request coverage."""

    native_request_sha256: str
    receipts: dict


@dataclass(frozen=True)
class DeliveredResultObservation:
    """Independent complete observation of one uniquely identified delivery.

    Binding comes from the actual delivery and observed prompt/session. Calls
    contain receipt and complete result object pairs. Additional operations
    are identified by stable digests. Cover every operation outside the A
    admission set that accessed or could access protected resources outside
    the enforced path, or whose output affected the accepted result. Return
    no observation when coverage is uncertain.
    """

    binding: dict
    delivery_id_sha256: str
    outcomes: tuple[tuple[dict, dict], ...]
    additional_operations: tuple[str, ...]


def sealed_result_calls(binding, outcomes, snapshot, tools, limit):
    """Match complete observed objects to every terminal admission in A's snapshot."""
    if (not isinstance(outcomes, (list, tuple)) or not isinstance(snapshot, (list, tuple))
            or not 1 <= len(outcomes) == len(snapshot) <= limit):
        raise ValueError("missing or inconsistent sealed D004 admissions")
    reports = []
    for pairs, observed in ((outcomes, True), (snapshot, False)):
        receipts, result_hashes = [], []
        for receipt, result in pairs:
            if observed:
                if not isinstance(result, dict):
                    raise ValueError("missing complete D004 object")
                result = digest(result)
            if not isinstance(result, str) or not DIGEST.fullmatch(result):
                raise ValueError("missing terminal D004 result digest")
            receipts.append(receipt)
            result_hashes.append(result)
        report = observation(binding, receipts)
        calls = validate_calls(report["calls"], tools, limit)
        reports.append({key: dict(row, result_sha256=sha)
                        for (key, row), sha in zip(calls.items(), result_hashes)})
    observed_calls, sealed_calls = reports
    if observed_calls != sealed_calls:
        raise ValueError("D004 result objects differ from sealed admissions")
    return [sealed_calls[key] for key in sorted(sealed_calls)]
