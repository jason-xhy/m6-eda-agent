"""DEC-034 behavior through signed updates, real temporary services and cold reads."""
import hashlib
import json
import os
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen
from uuid import uuid4
from unittest.mock import patch

from mac_companion import update_controller
from mac_companion.protocol import TaskError
from mac_companion.update_controller import (
    ServiceObservation, approve_staged_update, read_audit, recover_update,
    resume_staged_update, run_update, stage_update,
)
from mac_companion.update_manifest import canonical_manifest
from tests import test_mac_companion_updater as signed_fixture


SERVICE = """
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"version": VERSION, "healthy": HEALTHY}).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)
server = HTTPServer(("127.0.0.1", 0), Handler)
print(server.server_port, flush=True)
server.serve_forever()
"""


def worker(version, *, good=True, starts=True):
    if not starts:
        return "raise SystemExit('fixture candidate start failed')\n"
    return f"VERSION = {version!r}\nHEALTHY = {good!r}\n" + SERVICE


def bundle(prior, target, **conditions):
    keys = signed_fixture.SignedUpdaterTests()
    keys.setUp()
    artifact = signed_fixture.make_archive({"worker/companion.py": worker(target, **conditions).encode()})
    fields = json.loads(signed_fixture.manifest_for(artifact))
    release = f"companion-{target}"
    fields.update(release_id=release, artifact=f"{release}.tar.gz",
                  signature=f"{release}.sig", from_versions=[prior])
    raw = canonical_manifest(fields)
    return raw, keys.private.sign(raw), artifact, keys.public


def health(port):
    with urlopen(f"http://127.0.0.1:{port}/health", timeout=3) as response:
        return json.load(response)


def start_worker(root):
    release = (root / "active").read_text().strip()
    with (root / "worker.stderr").open("a") as errors:
        process = subprocess.Popen(
            [sys.executable, "-IB", str(root / "versions" / release / "worker/companion.py")],
            stdout=subprocess.PIPE, stderr=errors, text=True,
        )
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            port = process.stdout.readline() if selector.select(timeout=5) else ""
        if not port:
            raise RuntimeError("fixture service failed to start")
        return process, int(port)
    except Exception:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=5)
        raise
    finally:
        process.stdout.close()


def external(mode, root, argument):
    command = [sys.executable, "-B", "-m", "tests.blackbox.test_update_controller",
               mode, str(root), str(argument)]
    process = subprocess.run(command, capture_output=True, text=True, timeout=12)
    return command, process


def approval_expiry():
    return (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()


class ControllerContract(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.pointer = self.root / "active"
        self.pointer.write_text("companion-0.1.0\n")
        self.old_worker = self.root / "versions/companion-0.1.0/worker/companion.py"
        self.old_worker.parent.mkdir(parents=True)
        self.old_worker.write_text(worker("0.1.0"))
        self.process = None
        self.port = None
        self.restarts = []
        self.addCleanup(self.stop)
        self.restart()
        self.restarts.clear()

    def stop(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=5)

    def restart(self):
        release = self.pointer.read_text().strip()
        self.restarts.append(release)
        self.stop()
        self.process, self.port = start_worker(self.root)

    def healthy(self, version):
        try:
            return health(self.port) == {"version": version, "healthy": True}
        except URLError:
            return False

    def run_signed(self, identity, material):
        return run_update(identity, *material, self.root, platform="macos-arm64",
                          restart=self.restart, healthy=self.healthy)

    def cold(self, port):
        command, process = external("cold", self.root, port)
        self.assertEqual(process.returncode, 0, process.stderr)
        value = json.loads(process.stdout)
        self.assertNotEqual(value["reader_pid"], os.getpid())
        value["command"] = command
        return value

    def assert_current(self, value, version, healthy=True):
        self.assertEqual(value["pointer"], f"companion-{version}")
        self.assertEqual(value["health"], {"version": version, "healthy": healthy})

    def test_two_operations_keep_exact_prefix_and_cold_outcomes(self):
        first_id, second_id = str(uuid4()), str(uuid4())
        first_command, first_process = external("apply", self.root, f"{first_id},{self.port},0.1.0,0.2.0,yes")
        self.assertEqual(first_process.returncode, 0, first_process.stderr)
        first_run = json.loads(first_process.stdout)
        self.addCleanup(os.kill, first_run["service_pid"], signal.SIGTERM)
        first = first_run["terminal"]
        first_cold = self.cold(first_run["port"])
        original = (self.root / "update-audit.jsonl").read_bytes()
        second_command, second_process = external(
            "apply", self.root, f"{second_id},{first_run['port']},0.2.0,0.3.0,no",
        )
        self.assertEqual(second_process.returncode, 0, second_process.stderr)
        second_run = json.loads(second_process.stdout)
        self.addCleanup(os.kill, second_run["service_pid"], signal.SIGTERM)
        second = second_run["terminal"]
        second_cold = self.cold(second_run["port"])
        self.assertEqual(len({first["writer_pid"], second["writer_pid"],
                              first_cold["reader_pid"], second_cold["reader_pid"]}), 4)
        ledger = (self.root / "update-audit.jsonl").read_bytes()
        self.assertEqual(ledger[:len(original)], original)
        self.assertNotEqual(first_cold["reader_pid"], second_cold["reader_pid"])
        self.assert_current(first_cold, "0.2.0")
        self.assert_current(second_cold, "0.2.0")
        self.assertEqual(first["status"], "activated")
        self.assertEqual((second["status"], second["failure"]), ("rolled_back", "unhealthy"))
        self.assertEqual([row["healthy"] for row in second["health_checks"]], [True, False, True])
        self.assertEqual(first_cold["audit"]["terminal"], {first_id: first})
        self.assertEqual(second_cold["audit"]["terminal"], {first_id: first, second_id: second})
        self.assertEqual(second_cold["audit"]["pending"], {})
        print(json.dumps({"scenario": "two_operations",
                          "writer_commands": [first_command, second_command],
                          "service_pids": [first_run["service_pid"], second_run["service_pid"]],
                          "prefix_bytes": len(original), "prefix_sha256": hashlib.sha256(original).hexdigest(),
                          "retained_prefix_sha256": hashlib.sha256(ledger[:len(original)]).hexdigest(),
                          "first": first_cold, "second": second_cold}), flush=True)

    def test_start_append_failure_prevents_switch_or_restart(self):
        journal = self.root / "update-audit.jsonl"
        journal.mkdir()
        with self.assertRaises(IsADirectoryError) as raised:
            self.run_signed(str(uuid4()), bundle("0.1.0", "0.2.0"))
        journal.rmdir()
        self.assertEqual(self.restarts, [])
        result = self.cold(self.port)
        self.assert_current(result, "0.1.0")
        self.assertEqual(result["audit"]["records"], [])
        print(json.dumps({"scenario": "start_append_failure", "error": str(raised.exception),
                          "restarts": self.restarts, "cold": result}), flush=True)

    def test_candidate_start_failure_rolls_back(self):
        identity = str(uuid4())
        record = self.run_signed(identity, bundle("0.1.0", "0.2.0", starts=False))
        self.assertEqual((record["status"], record["failure"]), ("rolled_back", "restart_failed"))
        self.assertEqual(self.restarts, ["companion-0.2.0", "companion-0.1.0"])
        result = self.cold(self.port)
        self.assert_current(result, "0.1.0")
        self.assertEqual(result["audit"]["terminal"][identity], record)
        print(json.dumps({"scenario": "candidate_start_failure", "restarts": self.restarts,
                          "worker_stderr": (self.root / "worker.stderr").read_text(),
                          "cold": result}), flush=True)

    def test_rollback_unhealthy_is_a_failure(self):
        self.old_worker.write_text(worker("0.1.0", good=False))
        identity = str(uuid4())
        record = self.run_signed(identity, bundle("0.1.0", "0.2.0", good=False))
        self.assertEqual((record["status"], record["failure"]), ("rollback_failed", "unhealthy"))
        self.assertEqual([row["healthy"] for row in record["health_checks"]], [True, False, False])
        result = self.cold(self.port)
        self.assert_current(result, "0.1.0", healthy=False)
        self.assertEqual(result["audit"]["terminal"][identity], record)
        print(json.dumps({"scenario": "rollback_unhealthy", "restarts": self.restarts,
                          "cold": result}), flush=True)

    def test_process_termination_recovers_observation_without_replay(self):
        first_id, pending_id = str(uuid4()), str(uuid4())
        self.run_signed(first_id, bundle("0.1.0", "0.2.0"))
        prefix = (self.root / "update-audit.jsonl").read_bytes()
        command, crashed = external("crash", self.root, f"{pending_id},{self.port}")
        self.assertEqual(crashed.returncode, -signal.SIGKILL, crashed.stderr)
        evidence = json.loads(crashed.stdout)
        self.addCleanup(os.kill, evidence["service_pid"], signal.SIGTERM)
        cold = self.cold(evidence["port"])
        self.assert_current(cold, "0.3.0")
        self.assertEqual(list(cold["audit"]["pending"]), [pending_id])
        self.assertEqual(list(cold["audit"]["terminal"]), [first_id])
        self.assertEqual(cold["audit"]["pending"][pending_id]["writer_pid"], evidence["writer_pid"])
        recovery_command, recovered = external("recover", self.root, f"{pending_id},{evidence['port']}")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        record = json.loads(recovered.stdout)
        self.assertTrue(record["pointer_matches_service"])
        self.assertTrue(record["service_healthy"])
        self.assertEqual(record["historical_outcome"], "unknown")
        self.assertEqual(recover_update(pending_id, self.root, observe=self.fail), record)
        after = self.cold(evidence["port"])
        self.assertEqual(after["audit"]["pending"], {})
        self.assertEqual(len(after["audit"]["records"]), 4)
        self.assertTrue((self.root / "update-audit.jsonl").read_bytes().startswith(prefix))
        self.assertEqual(evidence["restarts"], 1)
        print(json.dumps({"scenario": "killed_before_terminal", "writer_command": command,
                          "returncode": crashed.returncode, "writer": evidence,
                          "recovery_command": recovery_command, "before": cold, "after": after}), flush=True)

    def assert_terminal_sync_failure(self, sync_directory):
        journal = self.root / "update-audit.jsonl"
        first_id, failed_id = str(uuid4()), str(uuid4())
        first = self.run_signed(first_id, bundle("0.1.0", "0.2.0"))
        prefix = journal.read_bytes()
        material = bundle("0.2.0", "0.3.0")
        real_sync = os.fsync
        reached_terminal = []
        failure = "directory sync failed" if sync_directory else "file sync failed"

        def fault(fd):
            is_directory = stat.S_ISDIR(os.fstat(fd).st_mode)
            if (not reached_terminal and is_directory == sync_directory
                    and self.restarts == ["companion-0.2.0", "companion-0.3.0"]):
                terminal = json.loads(journal.read_bytes().splitlines()[-1])
                self.assertEqual((terminal["event"], terminal["operation_id"]), ("finished", failed_id))
                reached_terminal.append(terminal["status"])
                raise OSError(failure)
            real_sync(fd)

        with patch("mac_companion.update_controller.os.fsync", side_effect=fault):
            with self.assertRaisesRegex(OSError, failure):
                self.run_signed(failed_id, material)
        self.assertEqual(reached_terminal, ["activated"])
        service_pid = self.process.pid
        pending_bytes = journal.read_bytes()
        self.assertTrue(pending_bytes.startswith(prefix))
        before = self.cold(self.port)
        self.assert_current(before, "0.3.0")
        self.assertEqual(before["audit"]["terminal"], {first_id: first})
        self.assertEqual(list(before["audit"]["pending"]), [failed_id])
        self.assertFalse(before["audit"]["truncated_tail"])
        with self.assertRaisesRegex(TaskError, "recover the pending"):
            self.run_signed(failed_id, material)
        command, reply = external("recover", self.root, f"{failed_id},{self.port}")
        self.assertEqual(reply.returncode, 0, reply.stderr)
        recovered = json.loads(reply.stdout)
        self.assertEqual(recovered["historical_outcome"], "unknown")
        self.assertEqual(recovered["active_release"], "companion-0.3.0")
        self.assertEqual(recovered["service_version"], "0.3.0")
        self.assertTrue(recovered["service_healthy"])
        self.assertEqual(self.run_signed(failed_id, material), recovered)
        self.assertEqual(self.restarts, ["companion-0.2.0", "companion-0.3.0"])
        self.assertEqual(self.process.pid, service_pid)
        self.assertTrue(journal.read_bytes().startswith(pending_bytes))
        after = self.cold(self.port)
        self.assertEqual(after["audit"]["terminal"], {first_id: first, failed_id: recovered})
        self.assertEqual(after["audit"]["pending"], {})
        self.assertEqual(len(after["audit"]["records"]), 4)
        print(json.dumps({"scenario": failure, "writer_pid": os.getpid(), "service_pid": service_pid,
                          "recovery_command": command, "prior_prefix_sha256": hashlib.sha256(prefix).hexdigest(),
                          "prefix_bytes_preserved": len(prefix), "restarts": self.restarts,
                          "before": before, "after": after}), flush=True)

    def test_terminal_file_sync_failure_leaves_cold_pending(self):
        self.assert_terminal_sync_failure(False)

    def test_terminal_directory_sync_failure_leaves_cold_pending(self):
        self.assert_terminal_sync_failure(True)

    def stage_in_child(self, identity, material):
        for name, value in zip(("manifest", "signature", "artifact", "key"), material):
            (self.root / name).write_bytes(value)
        _, process = external("stage-local", self.root, identity)
        self.assertEqual(process.returncode, 0, process.stderr)
        receipt = json.loads(process.stdout)
        self.assertNotEqual(receipt["pid"], os.getpid())
        self.assertEqual(receipt["stage"]["target_release"], "companion-0.2.0")
        self.assert_current(self.cold(self.port), "0.1.0")
        self.assertEqual(read_audit(self.root)["records"], [])
        self.assertEqual(self.restarts, [])
        approve_staged_update(identity, self.root, expires_at=approval_expiry())
        return receipt

    def resume(self, identity, material, root=None):
        return resume_staged_update(identity, *material, root or self.root,
                                    platform="macos-arm64", restart=self.restart,
                                    healthy=self.healthy)

    def test_approved_staging_resumes_in_separate_process_once(self):
        identity = str(uuid4())
        material = bundle("0.1.0", "0.2.0")
        origin = self.stage_in_child(identity, material)
        finished = self.resume(identity, material)
        self.assertEqual(finished["status"], "activated")
        self.assertEqual(finished["writer_pid"], os.getpid())
        self.assertNotEqual(finished["writer_pid"], origin["pid"])
        self.assertEqual(self.resume(identity, material), finished)
        with self.assertRaisesRegex(TaskError, "entry point"):
            self.run_signed(identity, material)
        with self.assertRaisesRegex(TaskError, "consumed"):
            approve_staged_update(identity, self.root, expires_at=approval_expiry())
        self.assertEqual(self.restarts, ["companion-0.2.0"])
        cold = self.cold(self.port)
        self.assert_current(cold, "0.2.0")
        self.assertEqual([row["event"] for row in cold["audit"]["records"]], ["started", "finished"])
        print(json.dumps({"scenario": "approved_stage_resume", "stage_pid": origin["pid"],
                          "terminal": finished, "cold_pid": cold["reader_pid"],
                          "health": cold["health"], "restarts": self.restarts}))

    def test_recovers_when_stage_directory_was_published_before_the_record(self):
        identity = str(uuid4())
        material = bundle("0.1.0", "0.2.0")
        for name, value in zip(("manifest", "signature", "artifact", "key"), material):
            (self.root / name).write_bytes(value)
        _, interrupted = external("crash-stage-publication", self.root, identity)
        self.assertEqual(interrupted.returncode, -signal.SIGKILL, interrupted.stderr)
        published = json.loads(interrupted.stdout)
        directory = self.root / "versions/companion-0.2.0"
        self.assertEqual(directory.stat().st_ino, published["inode"])
        self.assertFalse((self.root / f".update-stage-{identity}.json").exists())
        self.assert_current(self.cold(self.port), "0.1.0")
        _, retry = external("stage-local", self.root, identity)
        self.assertEqual(retry.returncode, 0, retry.stderr)
        recovered = json.loads(retry.stdout)
        self.assertNotEqual(recovered["pid"], published["pid"])
        self.assertEqual(directory.stat().st_ino, published["inode"])
        self.assertEqual(stage_update(identity, *material, self.root, platform="macos-arm64"),
                         recovered["stage"])
        with self.assertRaisesRegex(TaskError, "approval is missing"):
            self.resume(identity, material)
        before = self.cold(self.port)
        self.assert_current(before, "0.1.0")
        self.assertEqual(before["audit"]["records"], [])
        self.assertEqual(self.restarts, [])
        approve_staged_update(identity, self.root, expires_at=approval_expiry())
        finished = self.resume(identity, material)
        self.assertEqual(finished["status"], "activated")
        self.assertEqual(self.resume(identity, material), finished)
        self.assertEqual(self.restarts, ["companion-0.2.0"])
        after = self.cold(self.port)
        self.assert_current(after, "0.2.0")
        self.assertEqual([row["event"] for row in after["audit"]["records"]], ["started", "finished"])
        print(json.dumps({"scenario": "stage_publication_recovery", "interrupted": published,
                          "recovered": recovered, "before_approval": before,
                          "after_activation": after, "restarts": self.restarts}))

    def test_rejected_stages_never_switch_or_consume_approval(self):
        identity = str(uuid4())
        material = bundle("0.1.0", "0.2.0")
        self.stage_in_child(identity, material)
        path = self.root / f".update-approval-{identity}.json"
        raw_approval = path.read_bytes()
        approval = json.loads(raw_approval)
        payload = self.root / "versions/companion-0.2.0/worker/companion.py"
        raw_payload = payload.read_bytes()
        signature = (*material[:1], b"\x00" + material[1], *material[2:])
        artifact = (*material[:2], material[2] + b"changed", material[3])
        cases = []

        def check(label, verdict, input_material=material, root=None):
            with self.assertRaisesRegex(TaskError, verdict) as rejected:
                self.resume(identity, input_material, root)
            self.assertEqual(self.restarts, [])
            self.assert_current(self.cold(self.port), "0.1.0")
            self.assertEqual(read_audit(self.root)["records"], [])
            cases.append({"case": label, "verdict": str(rejected.exception),
                          "active": self.pointer.read_text().strip(),
                          "restart_count": len(self.restarts)})

        path.unlink()
        check("missing_approval", "approval is missing")
        path.write_text(json.dumps({**approval, "stage_sha256": "0" * 64}))
        check("wrong_approval", "approval does not match")
        path.write_text(json.dumps({**approval, "expires_at": "2000-01-01T00:00:00+00:00"}))
        check("expired_approval", "approval expired")
        path.write_bytes(raw_approval)
        check("changed_signature", "signed material changed", signature)
        check("changed_archive", "signed material changed", artifact)
        payload.write_bytes(b"changed")
        check("changed_payload", "contents changed")
        payload.write_bytes(raw_payload)
        extra = payload.with_name("extra.py")
        extra.symlink_to(payload)
        check("extra_symlink", "invalid staged update content")
        extra.unlink()
        copied = self.root / "different-installation"
        shutil.copytree(self.root, copied, ignore=shutil.ignore_patterns(copied.name))
        check("wrong_installation", "does not belong to this installation", root=copied)
        other_release = self.root / "versions/companion-0.0.9"
        other_release.mkdir()
        self.pointer.write_text("companion-0.0.9\n")
        with self.assertRaisesRegex(TaskError, "prior release changed"):
            self.resume(identity, material)
        self.assertEqual(self.pointer.read_text(), "companion-0.0.9\n")
        self.assertEqual(read_audit(self.root)["records"], [])
        self.assertEqual(self.restarts, [])
        cases.append({"case": "changed_prior_release", "verdict": "staged update prior release changed",
                      "active": self.pointer.read_text().strip(),
                      "restart_count": len(self.restarts)})
        self.pointer.write_text("companion-0.1.0\n")
        self.assertEqual(self.resume(identity, material)["status"], "activated")
        self.assertEqual(self.restarts, ["companion-0.2.0"])
        self.assertTrue(all(case["restart_count"] == 0 for case in cases))
        print(json.dumps({"scenario": "staged_rejections", "cases": cases}))

    def test_staged_update_rolls_back_to_healthy_previous_version(self):
        identity = str(uuid4())
        material = bundle("0.1.0", "0.2.0", good=False)
        self.stage_in_child(identity, material)
        terminal = self.resume(identity, material)
        self.assertEqual(terminal["status"], "rolled_back")
        self.assertEqual(self.resume(identity, material), terminal)
        self.assertEqual(self.restarts, ["companion-0.2.0", "companion-0.1.0"])
        self.assert_current(self.cold(self.port), "0.1.0")
        print(json.dumps({"scenario": "staged_rollback", "terminal": terminal,
                          "restarts": self.restarts}))

    def test_staged_update_recovers_after_process_termination_without_replay(self):
        identity = str(uuid4())
        material = bundle("0.1.0", "0.2.0")
        self.stage_in_child(identity, material)
        _, process = external("crash-staged", self.root, f"{identity},{self.port}")
        self.assertEqual(process.returncode, -signal.SIGKILL, process.stderr)
        observed = json.loads(process.stdout)
        self.addCleanup(os.kill, observed["service_pid"], signal.SIGTERM)
        self.assert_current(self.cold(observed["port"]), "0.2.0")
        with self.assertRaisesRegex(TaskError, "recover the pending update"):
            self.resume(identity, material)
        _, recovered = external("recover", self.root, f"{identity},{observed['port']}")
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        record = json.loads(recovered.stdout)
        self.assertEqual(record["historical_outcome"], "unknown")
        self.assertTrue(record["pointer_matches_service"])
        self.assertEqual(self.resume(identity, material), record)
        self.assertEqual(self.restarts, [])
        self.assertEqual(observed["restarts"], 1)
        print(json.dumps({"scenario": "staged_crash", "child": observed, "recovery": record}))

    def test_ordinary_task_runner_cannot_update(self):
        receipts = []
        for operation in ("update.stage", "update.approve", "update.activate", "update.rollback"):
            inbox = self.root / f"{operation}.json"
            outbox = self.root / f"{operation}-receipt.json"
            inbox.write_text(json.dumps({
                "schema_version": "1", "task_id": "staged-update-boundary",
                "operation": operation, "parameters": {}, "requested_by_commit": "a" * 40,
                "mode": "read_only", "expires_at": approval_expiry(),
            }))
            process = subprocess.run(
                [sys.executable, "-B", "-m", "mac_companion",
                 "--inbox", str(inbox), "--outbox", str(outbox)],
                capture_output=True, text=True, timeout=12,
            )
            self.assertEqual(process.returncode, 2, process.stderr)
            receipt = json.loads(outbox.read_text())
            self.assertIn("operation not allowlisted", json.dumps(receipt))
            receipts.append({"operation": operation, "exit": process.returncode, "receipt": receipt})
        self.assert_current(self.cold(self.port), "0.1.0")
        self.assertEqual(read_audit(self.root)["records"], [])
        self.assertEqual(self.restarts, [])
        print(json.dumps({"scenario": "ordinary_task_rejected", "receipts": receipts}))


def process_entry(mode, root, argument):
    if mode == "audit":
        print(json.dumps({"reader_pid": os.getpid(), "audit": read_audit(root)}))
        return
    if mode == "cold":
        print(json.dumps({"reader_pid": os.getpid(), "pointer": (root / "active").read_text().strip(),
                          "health": health(int(argument)), "audit": read_audit(root)}))
        return
    if mode in ("stage-local", "crash-staged", "crash-stage-publication"):
        material = tuple((root / name).read_bytes()
                         for name in ("manifest", "signature", "artifact", "key"))
        if mode == "stage-local":
            stage = stage_update(argument, *material, root, platform="macos-arm64")
            print(json.dumps({"pid": os.getpid(), "stage": stage}))
            return
        if mode == "crash-stage-publication":
            write_record = update_controller._write_local_record

            def interrupt(path, record):
                if path.name == f".update-stage-{argument}.json":
                    directory = root / "versions" / record["target_release"]
                    print(json.dumps({"pid": os.getpid(), "inode": directory.stat().st_ino}), flush=True)
                    os.kill(os.getpid(), signal.SIGKILL)
                write_record(path, record)

            with patch.object(update_controller, "_write_local_record", side_effect=interrupt):
                stage_update(argument, *material, root, platform="macos-arm64")
            raise AssertionError("stage publication was not interrupted")
    identity, port_text, *apply_args = argument.split(",")
    port = int(port_text)
    if mode == "recover":
        def observe():
            result = health(port)
            return ServiceObservation(result["version"], result["healthy"])
        print(json.dumps(recover_update(identity, root, observe=observe)))
        return
    service = None

    def restart():
        nonlocal service, port
        if service is not None:
            service.terminate()
            service.wait(timeout=5)
        service, port = start_worker(root)

    def check(version):
        result = health(port)
        if mode in ("crash", "crash-staged") and service is not None:
            assert result == {"version": version, "healthy": True}
            print(json.dumps({"writer_pid": os.getpid(), "service_pid": service.pid,
                              "port": port, "restarts": 1}), flush=True)
            os.kill(os.getpid(), signal.SIGKILL)
        return result == {"version": version, "healthy": True}

    if mode == "apply":
        prior, target, good = apply_args
        terminal = run_update(identity, *bundle(prior, target, good=good == "yes"),
                              root, platform="macos-arm64", restart=restart, healthy=check)
        print(json.dumps({"terminal": terminal, "service_pid": service.pid, "port": port}))
    elif mode == "crash":
        run_update(identity, *bundle("0.2.0", "0.3.0"), root, platform="macos-arm64",
                   restart=restart, healthy=check)
    elif mode == "crash-staged":
        resume_staged_update(identity, *material, root, platform="macos-arm64",
                             restart=restart, healthy=check)


if __name__ == "__main__":
    mode, path, argument = sys.argv[1:]
    process_entry(mode, Path(path), argument)
from unittest.mock import patch
