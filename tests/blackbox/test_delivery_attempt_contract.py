"""Behavioral contract: durable stale-send and reconciliation fencing.

Uses public APIs only; a fake conversation receipt represents an external
observation, not a real ChatGPT send.
"""
import tempfile
import unittest
from pathlib import Path

from mac_companion.delivery import (
    DeliveryError, enqueue, claim_next, acknowledge, retry_definite_failure,
    mark_ambiguous, resolve_unknown, recover_expired_sends, get_delivery,
)


class DeliveryAttemptContractTests(unittest.TestCase):
    def test_crash_retry_and_delayed_ack_do_not_override_current_attempt(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.db"
            enqueue(path, message_id="MSG-001", transport="chatgpt.ui",
                    payload={"task_id": "TASK-001"}, now=100)
            first = claim_next(path, transport="chatgpt.ui", now=100, lease_seconds=5)
            recover_expired_sends(path, now=105)
            self.assertIsNone(claim_next(path, transport="chatgpt.ui", now=106))
            resolve_unknown(path, message_id="MSG-001", attempt=first["attempt"],
                            delivered=False, now=107)
            second = claim_next(path, transport="chatgpt.ui", now=107)
            self.assertGreater(second["attempt"], first["attempt"])
            with self.assertRaises(DeliveryError):
                acknowledge(path, message_id="MSG-001", attempt=first["attempt"],
                            receipt="chat:old", now=108)
            with self.assertRaises(DeliveryError):
                retry_definite_failure(path, message_id="MSG-001", attempt=first["attempt"],
                                       error_code="HTTP_503", now=108)
            self.assertEqual(get_delivery(path, "MSG-001")["status"], "sending")
            mark_ambiguous(path, message_id="MSG-001", attempt=second["attempt"], now=109)
            with self.assertRaises(DeliveryError):
                resolve_unknown(path, message_id="MSG-001", attempt=first["attempt"],
                                delivered=False, now=110)
            self.assertIsNone(claim_next(path, transport="chatgpt.ui", now=111))
            resolve_unknown(path, message_id="MSG-001", attempt=second["attempt"],
                            delivered=True, receipt="chat:verified", now=112)
            self.assertEqual(get_delivery(path, "MSG-001")["receipt"], "chat:verified")
            self.assertIsNone(claim_next(path, transport="chatgpt.ui", now=113))
