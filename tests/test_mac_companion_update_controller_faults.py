"""White-box DEC-034 journal faults, serialized replay and recovery."""
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from mac_companion import update_controller as controller
from mac_companion.protocol import TaskError
from tests.blackbox.test_update_controller import approval_expiry, bundle, external


class ControllerFaults(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.pointer = self.root / "active"
        self.pointer.write_text("companion-0.1.0\n")
        (self.root / "versions/companion-0.1.0").mkdir(parents=True)
        self.journal = self.root / "update-audit.jsonl"
        self.restarts = []

    def restart(self):
        self.restarts.append(self.pointer.read_text().strip())

    def run_signed(self, identity, material, *, restart=None, healthy=None):
        return controller.run_update(
            identity, *material, self.root, platform="macos-arm64",
            restart=restart or self.restart, healthy=healthy or (lambda _: True),
        )

    def test_incomplete_stage_retries_only_with_evidence_of_ownership(self):
        identity = str(uuid4())
        material = bundle("0.1.0", "0.2.0")
        stage_path = self.root / f".update-stage-{identity}.json"
        target = self.root / "versions/companion-0.2.0"
        write_record = controller._write_local_record

        def stage(operation=identity, bundle_material=material, root=None):
            return controller.stage_update(operation, *bundle_material, root or self.root,
                                           platform="macos-arm64")

        def interrupt(path, record):
            if path == stage_path:
                raise OSError("publication interrupted")
            write_record(path, record)

        with patch.object(controller, "_write_local_record", side_effect=interrupt):
            with self.assertRaisesRegex(OSError, "publication interrupted"):
                stage()
        self.assertFalse(stage_path.exists())
        self.assertTrue(target.is_dir())
        with self.assertRaisesRegex(TaskError, "not owned"):
            stage(str(uuid4()))
        alternate_material = bundle("0.1.0", "0.2.0", good=False)
        with self.assertRaisesRegex(TaskError, "intent does not match"):
            stage(bundle_material=alternate_material)
        copied = self.root.parent / f"copied-{identity}"
        self.addCleanup(shutil.rmtree, copied)
        shutil.copytree(self.root, copied)
        with self.assertRaisesRegex(TaskError, "intent does not match"):
            stage(root=copied)
        payload = target / "worker/companion.py"
        original = payload.read_bytes()
        payload.write_bytes(b"changed")
        with self.assertRaisesRegex(TaskError, "contents changed"):
            stage()
        payload.write_bytes(original)
        original_dir = target.with_name("preserved-dir")
        target.rename(original_dir)
        shutil.copytree(original_dir, target)
        with self.assertRaisesRegex(TaskError, "not owned"):
            stage()
        shutil.rmtree(target)
        original_dir.rename(target)
        record = stage()
        self.assertEqual(stage(), record)
        with self.assertRaisesRegex(TaskError, "existing stage does not match"):
            stage(bundle_material=alternate_material)
        self.assertFalse((self.root / f".update-stage-intent-{identity}.json").exists())
        self.assertEqual(self.pointer.read_text(), "companion-0.1.0\n")
        self.assertFalse(self.journal.exists())

    def test_stage_persists_before_approval_and_activates_once(self):
        identity = str(uuid4())
        material = bundle("0.1.0", "0.2.0")
        controller.stage_update(identity, *material, self.root, platform="macos-arm64")

        def resume():
            return controller.resume_staged_update(identity, *material, self.root,
                                                   platform="macos-arm64", restart=self.restart,
                                                   healthy=lambda _: True)

        with self.assertRaisesRegex(TaskError, "approval is missing"):
            resume()
        self.assertEqual(self.restarts, [])
        controller.approve_staged_update(identity, self.root, expires_at=approval_expiry())
        result = resume()
        self.assertEqual(result["status"], "activated")
        self.assertEqual(resume(), result)
        self.assertEqual(self.restarts, ["companion-0.2.0"])

    def test_torn_terminal_keeps_complete_prefix_and_recovers_once(self):
        first_id, torn_id = str(uuid4()), str(uuid4())
        self.run_signed(first_id, bundle("0.1.0", "0.2.0"))
        prefix = self.journal.read_bytes()
        original_append = controller._append
        raw_tail = b""

        def torn_append(root, record, **options):
            nonlocal raw_tail
            if record["event"] == "finished":
                # Even well-formed JSON without its framing newline is uncommitted.
                raw_tail = json.dumps(record).encode()
                with self.journal.open("ab") as stream:
                    stream.write(raw_tail)
                    stream.flush()
                    os.fsync(stream.fileno())
                raise OSError("injected terminal write interruption")
            return original_append(root, record, **options)

        material = bundle("0.2.0", "0.3.0")
        with patch.object(controller, "_append", side_effect=torn_append):
            with self.assertRaisesRegex(OSError, "terminal write interruption"):
                self.run_signed(torn_id, material)
        original = self.journal.read_bytes()
        self.assertTrue(original.startswith(prefix))
        self.assertTrue(original.endswith(raw_tail))
        cold_command, cold = external("audit", self.root, "")
        self.assertEqual(cold.returncode, 0, cold.stderr)
        cold_result = json.loads(cold.stdout)
        self.assertNotEqual(cold_result["reader_pid"], os.getpid())
        audit = cold_result["audit"]
        self.assertTrue(audit["truncated_tail"])
        self.assertEqual(list(audit["terminal"]), [first_id])
        self.assertEqual(list(audit["pending"]), [torn_id])
        with self.assertRaisesRegex(TaskError, "recover the pending"):
            self.run_signed(torn_id, material)
        with self.assertRaisesRegex(TaskError, "recover the pending"):
            self.run_signed(str(uuid4()), bundle("0.3.0", "0.4.0"))
        with self.assertRaisesRegex(OSError, "observation unavailable"):
            def unavailable():
                raise OSError("observation unavailable")
            controller.recover_update(torn_id, self.root, observe=unavailable)
        self.assertEqual(self.journal.read_bytes(), original)
        recovered = controller.recover_update(
            torn_id, self.root, observe=lambda: controller.ServiceObservation("0.2.0", True),
        )
        self.assertFalse(recovered["pointer_matches_service"])
        self.assertTrue(recovered["service_healthy"])
        self.assertEqual(recovered["historical_outcome"], "unknown")
        self.assertEqual(self.run_signed(torn_id, material), recovered)
        self.assertEqual(self.restarts, ["companion-0.2.0", "companion-0.3.0"])
        final_bytes = self.journal.read_bytes()
        self.assertTrue(final_bytes.startswith(original))
        self.assertEqual(final_bytes[len(original):len(original) + 2], b"\x00\n")
        final = controller.read_audit(self.root)
        self.assertEqual(final["damaged_lines"], [4])
        self.assertFalse(final["truncated_tail"])
        self.assertEqual(final["pending"], {})
        self.assertEqual(len(final["records"]), 4)
        print(json.dumps({"scenario": "torn_terminal", "operation_id": torn_id,
                          "writer_pid": os.getpid(), "restarts": self.restarts,
                          "cold_reader_pid": cold_result["reader_pid"], "cold_command": cold_command,
                          "prefix_sha256": hashlib.sha256(prefix).hexdigest(),
                          "before": audit, "after": final}), flush=True)

    def test_concurrent_reentry_serializes_update(self):
        identity = str(uuid4())
        material = bundle("0.1.0", "0.2.0")
        inside_restart = Event()
        complete_restart = Event()
        started_reentry = Event()

        def slow_restart():
            self.restart()
            inside_restart.set()
            if not complete_restart.wait(5):
                raise TimeoutError("test did not release the restart")

        def reenter():
            started_reentry.set()
            return self.run_signed(identity, material)

        with ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(self.run_signed, identity, material, restart=slow_restart)
            try:
                self.assertTrue(inside_restart.wait(5))
                second = workers.submit(reenter)
                self.assertTrue(started_reentry.wait(5))
                self.assertFalse(second.done())
            finally:
                complete_restart.set()
            self.assertEqual(first.result(timeout=5), second.result(timeout=5))
        self.assertEqual(self.restarts, ["companion-0.2.0"])
        self.assertEqual(len(controller.read_audit(self.root)["records"]), 2)
        with self.assertRaisesRegex(TaskError, "different manifest"):
            self.run_signed(identity, bundle("0.2.0", "0.3.0"))

    def test_start_fsync_failure_never_calls_restart(self):
        identity = str(uuid4())
        with patch.object(controller.os, "fsync", side_effect=OSError("start fsync failed")):
            with self.assertRaisesRegex(OSError, "start fsync failed"):
                self.run_signed(identity, bundle("0.1.0", "0.2.0"))
        self.assertEqual(self.restarts, [])
        self.assertEqual(self.pointer.read_text(), "companion-0.1.0\n")
        self.assertEqual(list(controller.read_audit(self.root)["pending"]), [identity])

    def test_recovery_sync_failure_preserves_torn_tail_for_retry(self):
        identity = str(uuid4())
        material = bundle("0.1.0", "0.2.0")
        original_append = controller._append
        tail = b'{"event":"finished"'

        def interrupt(root, record, **options):
            if record["event"] == "finished":
                with self.journal.open("ab") as stream:
                    stream.write(tail)
                raise OSError("terminal interrupted")
            return original_append(root, record, **options)

        with patch.object(controller, "_append", side_effect=interrupt):
            with self.assertRaisesRegex(OSError, "terminal interrupted"):
                self.run_signed(identity, material)
        prefix = self.journal.read_bytes()
        observer = lambda: controller.ServiceObservation("0.2.0", True)
        with patch.object(controller.os, "fsync", side_effect=[OSError("recovery fsync failed"), None]):
            with self.assertRaisesRegex(OSError, "recovery fsync failed"):
                controller.recover_update(identity, self.root, observe=observer)
        self.assertEqual(self.journal.read_bytes(), prefix)
        pending = controller.read_audit(self.root)
        self.assertTrue(pending["truncated_tail"])
        self.assertEqual(list(pending["pending"]), [identity])
        recovered = controller.recover_update(identity, self.root, observe=observer)
        self.assertEqual(recovered["historical_outcome"], "unknown")
        self.assertEqual(controller.read_audit(self.root)["terminal"], {identity: recovered})
        self.assertEqual(self.restarts, ["companion-0.2.0"])

    def test_invalid_signature_records_failure_without_restart(self):
        raw, signature, artifact, public = bundle("0.1.0", "0.2.0")
        changed_signature = bytes([signature[0] ^ 1]) + signature[1:]
        result = self.run_signed(str(uuid4()), (raw, changed_signature, artifact, public))
        self.assertEqual((result["status"], result["failure"]), ("failed", "before_restart"))
        self.assertEqual(result["active_release"], "companion-0.1.0")
        self.assertEqual(self.restarts, [])

    def test_unknown_recovery_and_invalid_id_create_no_journal(self):
        with self.assertRaisesRegex(TaskError, "requires a UUID"):
            self.run_signed("invalid", bundle("0.1.0", "0.2.0"))
        with self.assertRaisesRegex(TaskError, "was not recorded"):
            controller.recover_update(str(uuid4()), self.root, observe=self.fail)
        self.assertFalse(self.journal.exists())
