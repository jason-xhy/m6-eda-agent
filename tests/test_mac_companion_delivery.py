import os
import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mac_companion.delivery import (
    DeliveryError, acknowledge, claim_next, enqueue, get_delivery,
    mark_ambiguous, recover_expired_sends, resolve_unknown,
    retry_definite_failure,
)


class DeliveryQueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "state" / "delivery.sqlite3"

    def enqueue_one(self, message_id="chat-task-001", transport="chatgpt.ui"):
        self.assertTrue(enqueue(
            self.db, message_id=message_id, transport=transport,
            payload={"task_id": "M6-001", "prompt": "inspect demo"},
            now=100,
        ))

    def test_enqueue_is_durable_and_idempotent(self):
        self.enqueue_one()
        self.assertFalse(enqueue(
            self.db, message_id="chat-task-001", transport="chatgpt.ui",
            payload={"prompt": "inspect demo", "task_id": "M6-001"}, now=101,
        ))
        row = get_delivery(self.db, "chat-task-001")
        self.assertEqual(row["status"], "pending")
        self.assertEqual(row["attempts"], 0)

    def test_reject_message_id_reuse_with_different_payload_or_transport(self):
        self.enqueue_one()
        with self.assertRaisesRegex(DeliveryError, "different content"):
            enqueue(self.db, message_id="chat-task-001", transport="chatgpt.ui",
                    payload={"task_id": "OTHER"}, now=101)
        with self.assertRaisesRegex(DeliveryError, "different content"):
            enqueue(self.db, message_id="chat-task-001", transport="github.outbox",
                    payload={"task_id": "M6-001", "prompt": "inspect demo"}, now=101)

    def test_claim_is_atomic_and_not_due_before_backoff(self):
        self.enqueue_one()
        first = claim_next(self.db, transport="chatgpt.ui", now=100, lease_seconds=10)
        self.assertEqual(first["attempt"], 1)
        due = retry_definite_failure(self.db, message_id="chat-task-001",
                                     error_code="HTTP_503", now=100)
        self.assertEqual(due, 102)
        self.assertIsNone(claim_next(self.db, transport="chatgpt.ui", now=101))
        second = claim_next(self.db, transport="chatgpt.ui", now=102)
        self.assertEqual(second["attempt"], 2)

    def test_acknowledgement_is_idempotent_and_receipt_bound(self):
        self.enqueue_one()
        claim_next(self.db, transport="chatgpt.ui", now=100)
        acknowledge(self.db, message_id="chat-task-001", receipt="chat:abc123", now=101)
        acknowledge(self.db, message_id="chat-task-001", receipt="chat:abc123", now=102)
        self.assertEqual(get_delivery(self.db, "chat-task-001")["status"], "delivered")
        with self.assertRaisesRegex(DeliveryError, "conflicting"):
            acknowledge(self.db, message_id="chat-task-001", receipt="chat:other", now=103)

    def test_ambiguous_send_is_never_automatically_retried(self):
        self.enqueue_one()
        claim_next(self.db, transport="chatgpt.ui", now=100)
        mark_ambiguous(self.db, message_id="chat-task-001", error_code="ACK_UNKNOWN", now=101)
        self.assertEqual(get_delivery(self.db, "chat-task-001")["status"], "unknown")
        self.assertIsNone(claim_next(self.db, transport="chatgpt.ui", now=9999))
        with self.assertRaisesRegex(DeliveryError, "only a sending"):
            retry_definite_failure(self.db, message_id="chat-task-001",
                                   error_code="HTTP_503", now=102)

    def test_expired_inflight_lease_becomes_unknown_not_pending(self):
        self.enqueue_one()
        claim_next(self.db, transport="chatgpt.ui", now=100, lease_seconds=10)
        self.assertEqual(recover_expired_sends(self.db, now=109), [])
        self.assertEqual(recover_expired_sends(self.db, now=110), ["chat-task-001"])
        self.assertEqual(get_delivery(self.db, "chat-task-001")["status"], "unknown")
        self.assertIsNone(claim_next(self.db, transport="chatgpt.ui", now=1000))

    def test_unknown_can_only_be_resolved_after_reconciliation(self):
        self.enqueue_one()
        claim_next(self.db, transport="chatgpt.ui", now=100)
        mark_ambiguous(self.db, message_id="chat-task-001", now=101)
        with self.assertRaisesRegex(DeliveryError, "verified receipt"):
            resolve_unknown(self.db, message_id="chat-task-001", delivered=True, now=102)
        resolve_unknown(self.db, message_id="chat-task-001", delivered=True,
                        receipt="chat:verified", now=102)
        self.assertEqual(get_delivery(self.db, "chat-task-001")["status"], "delivered")

    def test_unknown_confirmed_not_delivered_can_be_requeued(self):
        self.enqueue_one()
        claim_next(self.db, transport="chatgpt.ui", now=100)
        mark_ambiguous(self.db, message_id="chat-task-001", now=101)
        resolve_unknown(self.db, message_id="chat-task-001", delivered=False, now=102)
        retry = claim_next(self.db, transport="chatgpt.ui", now=102)
        self.assertEqual(retry["attempt"], 2)

    def test_definite_failure_uses_bounded_exponential_backoff(self):
        self.enqueue_one()
        claim_next(self.db, transport="chatgpt.ui", now=100)
        self.assertEqual(retry_definite_failure(self.db, message_id="chat-task-001",
                                                error_code="HTTP_429", now=100), 102)
        claim_next(self.db, transport="chatgpt.ui", now=102)
        self.assertEqual(retry_definite_failure(self.db, message_id="chat-task-001",
                                                error_code="HTTP_429", now=102), 106)
        claim_next(self.db, transport="chatgpt.ui", now=106)
        self.assertEqual(retry_definite_failure(self.db, message_id="chat-task-001",
                                                error_code="HTTP_429", now=106,
                                                base_delay=2, max_delay=3), 109)

    def test_max_attempts_moves_message_to_failed(self):
        self.enqueue_one()
        claim_next(self.db, transport="chatgpt.ui", now=100)
        self.assertIsNone(retry_definite_failure(
            self.db, message_id="chat-task-001", error_code="HTTP_400",
            now=100, max_attempts=1,
        ))
        self.assertEqual(get_delivery(self.db, "chat-task-001")["status"], "failed")

    def test_invalid_payload_and_bounds_rejected(self):
        with self.assertRaisesRegex(DeliveryError, "canonical JSON"):
            enqueue(self.db, message_id="chat-task-002", transport="chatgpt.ui",
                    payload={"value": object()}, now=100)
        with self.assertRaisesRegex(DeliveryError, "lease_seconds"):
            claim_next(self.db, transport="chatgpt.ui", now=100, lease_seconds=1)

    def test_stored_payload_tampering_fails_closed(self):
        self.enqueue_one()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE deliveries SET payload_json=? WHERE message_id=?",
                       ('{"prompt":"tampered"}', "chat-task-001"))
        with self.assertRaisesRegex(DeliveryError, "digest mismatch"):
            claim_next(self.db, transport="chatgpt.ui", now=100)
        self.assertEqual(get_delivery(self.db, "chat-task-001")["status"], "failed")

    @unittest.skipIf(os.name == "nt", "POSIX permission test")
    def test_state_directory_must_be_private(self):
        shared = Path(self.tmp.name) / "shared"
        shared.mkdir(mode=0o755)
        os.chmod(shared, 0o755)
        with self.assertRaisesRegex(DeliveryError, "must be private"):
            enqueue(shared / "delivery.sqlite3", message_id="chat-task-003",
                    transport="chatgpt.ui", payload={"text": "private"}, now=100)

    @unittest.skipIf(os.name == "nt", "POSIX permission test")
    def test_database_file_is_created_private(self):
        self.enqueue_one()
        mode = self.db.stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)
