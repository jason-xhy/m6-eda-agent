"""Shared D004 evidence fields, independent of adapters and persistence."""
import re
from dataclasses import dataclass

from mac_orchestrator.receipt_scope import HEX as DIGEST, digest

SESSION_REF = re.compile(r"^[A-Za-z0-9_.:-]{1,256}$")


def native_request_digest(session_ref: str, user_message_id: str, exchange_id: str) -> str:
    """Synthetic contract for independently observed native identifiers."""
    return digest(["d004-native-request-v1", session_ref, user_message_id, exchange_id])


@dataclass(frozen=True)
class CompleteChatObservation:
    """Output of a trusted whole-turn reader after verifying request coverage."""

    native_request_sha256: str
    receipts: dict
