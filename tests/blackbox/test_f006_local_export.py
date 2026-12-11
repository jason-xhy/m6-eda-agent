import os
import multiprocessing
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from f006_export.envelope import Registration, canonical, decode, digest
from f006_export.journal import collect
from mac_companion import delivery, supervisor
from mac_companion.f006_sources import SqliteSource, WatchdogSource, opaque_source_id
from tests.test_mac_companion_supervisor import fixture_reports


STAMP = "2026-12-11T01:00:00Z"


def _hold_committed_wal(path, ready, release):
    with closing(sqlite3.connect(path)) as owner:
        owner.execute("PRAGMA wal_autocheckpoint=0")
        with owner:
            owner.execute("UPDATE deliveries SET status='unknown'")
        ready.set()
        release.wait(15)


class LocalExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.source = root / "owner"
        self.source.mkdir(mode=0o700)
        self.addCleanup(self.source.chmod, 0o700)
        self.journal = root / "export.sqlite"

    def freeze(self, path):
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=DELETE").fetchone()
        path.chmod(0o400)
        self.source.chmod(0o500)
        if os.access(path, os.W_OK):
            self.skipTest("root bypasses fixture filesystem permissions")

    def inventory(self):
        return {p.name: (p.stat().st_ino, p.stat().st_mode, p.read_bytes())
                for p in self.source.iterdir()}

    def events(self):
        with closing(sqlite3.connect(self.journal)) as db:
            return [decode(raw) for raw, in db.execute("SELECT envelope FROM events ORDER BY sequence")]

    def test_supervisor_preclaim_and_claimed_snapshot_without_legacy_access(self):
        path = self.source / "tasks.sqlite"
        for task, project in (("task-other", "other"), ("task-one", "project"), ("task-two", "project")):
            supervisor.create_task(path, task_id=task, project_id=project, kind="engineering",
                                   title="private-prompt", objective="/private/hidden",
                                   acceptance_criteria=["fixture"], now=1700000000)
        supervisor.claim_next(path, builder_id="builder", workspace_id="workspace", now=1700000001)
        self.freeze(path)
        before = self.inventory()
        reg = Registration("tasks", "F003", "device", "project",
                           task_ids=frozenset({"task-one", "task-two", "task-other"}))
        source = SqliteSource(path, "F003", "project", "device", "tasks")
        with patch.object(supervisor, "_connect", side_effect=AssertionError("legacy connection")):
            first = collect(self.journal, reg, source, observed_at=STAMP, limit=1)
            second = collect(self.journal, reg, source, observed_at=STAMP, limit=1)
            third = collect(self.journal, reg, source, observed_at=STAMP, limit=1)
        self.assertEqual([(r.status, r.emitted, r.end) for r in (first, second, third)],
                         [("available", 0, False), ("available", 1, False), ("available", 1, True)])
        events = self.events()
        self.assertEqual([e["source_sequence"] for e in events], [1, 2])
        self.assertEqual([e["attempt"] for e in events], [1, 0])
        self.assertEqual([e["payload"]["state"] for e in events], ["running", "ready"])
        self.assertEqual(self.inventory(), before)
        for p in self.journal.parent.glob("export.sqlite*"):
            self.assertNotIn(b"private-prompt", p.read_bytes())
            self.assertNotIn(b"/private/hidden", p.read_bytes())
            self.assertNotIn(b"task-other", p.read_bytes())

    def test_supervisor_candidate_follows_current_attempt(self):
        path = self.source / "tasks.sqlite"
        task = "task-candidate"
        supervisor.create_task(path, task_id=task, project_id="project", kind="engineering",
                               title="fixture", objective="fixture",
                               acceptance_criteria=["fixture"], max_attempts=2)
        reg = Registration("tasks", "F003", "device", "project", task_ids=frozenset({task}))
        source = SqliteSource(path, "F003", "project", "device", "tasks")

        def exported(attempt, state, commit):
            self.freeze(path)
            try:
                before = self.inventory()
                result = collect(self.journal, reg, source, observed_at=STAMP)
                self.assertEqual((result.status, result.emitted), ("available", 1), result)
                event = self.events()[-1]
                self.assertEqual((event["attempt"], event["payload"]["state"],
                                  event["candidate_commit"]), (attempt, state, commit))
                self.assertEqual(self.inventory(), before)
            finally:
                self.source.chmod(0o700)
                path.chmod(0o600)

        exported(0, "ready", None)
        supervisor.claim_next(path, builder_id="builder", workspace_id="workspace")
        exported(1, "running", None)
        supervisor.submit_for_evaluation(path, task_id=task, builder_id="builder",
                                         evidence=fixture_reports())
        exported(1, "awaiting_evaluation", "a" * 40)
        supervisor.evaluate_task(path, task_id=task, evaluator_id="evaluator",
                                 evaluator_workspace_id="other-workspace",
                                 verdict="changes_requested", evidence=fixture_reports(role="evaluator"))
        supervisor.claim_next(path, builder_id="builder", workspace_id="workspace")
        exported(2, "running", None)
        supervisor.submit_for_evaluation(path, task_id=task, builder_id="builder",
                                         evidence=fixture_reports(attempt=2, commit="b" * 40))
        exported(2, "awaiting_evaluation", "b" * 40)

    def test_delivery_unknown_and_failed_source_preserve_original(self):
        path = self.source / "delivery.sqlite"
        delivery.enqueue(path, message_id="message-one", transport="fixture",
                         payload={"prompt": "private-token"}, now=1700000000, project_id="project")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE deliveries SET status='unknown'")
        self.freeze(path)
        before = self.inventory()
        reg = Registration("messages", "F002", "device", "project",
                           message_ids=frozenset({"message-one"}))
        source = SqliteSource(path, "F002", "project", "device", "messages")
        with patch.object(delivery, "_connect", side_effect=AssertionError("legacy connection")):
            self.assertEqual(collect(self.journal, reg, source, observed_at=STAMP).emitted, 1)
            self.assertEqual(collect(self.journal, reg, source, observed_at=STAMP).emitted, 0)
        self.assertEqual(self.inventory(), before)
        original = self.events()
        self.assertEqual(original[0]["payload"], {"message_id": "message-one", "state": "unknown"})
        self.assertNotIn(b"private-token", self.journal.read_bytes())
        self.source.chmod(0o700)
        path.rename(path.with_suffix(".offline"))
        result = collect(self.journal, reg, source, observed_at="2026-12-11T02:00:00Z")
        self.assertEqual((result.status, result.error, result.emitted), ("unavailable", "missing", 0))
        self.assertEqual(self.events(), original)

    def test_watchdog_no_scan_committed_scan_repeat_and_conflict(self):
        reg = Registration("workers", "Watchdog", "device", "project",
                           worker_ids=frozenset({"worker"}))
        identity = {"device": "device", "stream": "workers", "project": "project", "session": "session",
                    "epoch": 1, "version": "2", "publisher": "owner"}
        trusted = set()
        source = WatchdogSource(self.source, "device", "workers", "project", "session", 1,
                                "owner", lambda raw: digest(raw) in trusted)
        def publish(scan):
            manifest = canonical({**identity, "scan": scan})
            trusted.add(digest(manifest))
            (self.source / "manifest.json").write_bytes(manifest)

        def scan(phase):
            snapshot = canonical({**identity, "generation": 1, "scan_at": STAMP, "workers": [
                {"worker_id": "worker", "phase": phase, "raw_freshness": "recent", "heartbeat_at": STAMP}
            ]})
            sha = digest(snapshot)
            (self.source / (sha + ".json")).write_bytes(snapshot)
            return {"generation": 1, "sha256": sha}

        self.assertEqual(collect(self.journal, reg, source, observed_at=STAMP).error, "missing")
        staged = scan("idle")
        publish(None)
        before = self.inventory()
        self.assertEqual(collect(self.journal, reg, source, observed_at=STAMP).status, "unobserved")
        self.assertEqual(self.inventory(), before)
        publish(staged)
        before = self.inventory()
        self.assertEqual(collect(self.journal, reg, source, observed_at=STAMP).emitted, 1)
        self.assertEqual(collect(self.journal, reg, source, observed_at=STAMP).emitted, 0)
        self.assertEqual(self.events()[0]["payload"]["phase"], "idle")
        self.assertEqual(self.inventory(), before)
        publish(scan("polling"))
        self.assertEqual(collect(self.journal, reg, source, observed_at=STAMP).error, "conflict")
        self.assertEqual(len(self.events()), 1)

    def test_committed_live_wal_read_preserves_database_and_sidecars(self):
        path = self.source / "delivery.sqlite"
        delivery.enqueue(path, message_id="message-one", transport="fixture",
                         payload={}, now=1700000000, project_id="project")
        reg = Registration("messages", "F002", "device", "project",
                           message_ids=frozenset({"message-one"}))
        source = SqliteSource(path, "F002", "project", "device", "messages")
        ctx = multiprocessing.get_context("spawn")
        ready, release = ctx.Event(), ctx.Event()
        owner = ctx.Process(target=_hold_committed_wal, args=(path, ready, release))
        owner.start()
        try:
            self.assertTrue(ready.wait(10))
            for p in self.source.iterdir():
                p.chmod(0o400)
            self.source.chmod(0o500)
            try:
                if os.access(path, os.W_OK):
                    self.skipTest("root bypasses fixture filesystem permissions")
                before = self.inventory()
                self.assertEqual(set(before), {"delivery.sqlite", "delivery.sqlite-wal", "delivery.sqlite-shm"})
                result = collect(self.journal, reg, source, observed_at=STAMP)
                self.assertEqual((result.status, result.error, result.emitted), ("available", None, 1))
                self.assertEqual(self.events()[0]["payload"]["state"], "unknown")
                self.assertEqual(self.inventory(), before)
            finally:
                self.source.chmod(0o700)
                for p in self.source.iterdir():
                    p.chmod(0o600)
        finally:
            release.set()
            owner.join(10)
            if owner.is_alive():
                owner.terminate()
                owner.join()
        self.assertEqual(owner.exitcode, 0)

    @unittest.skipUnless(sys.platform == "darwin", "Mac read sandbox")
    def test_mac_collector_reads_live_wal_without_touching_same_process_writer(self):
        path = self.source / "delivery.sqlite"
        delivery.enqueue(path, message_id="message-one", transport="fixture",
                         payload={}, now=1700000000, project_id="project")
        reg = Registration("messages", "F002", "device", "project",
                           message_ids=frozenset({"message-one"}))
        source = SqliteSource(path, "F002", "project", "device", "messages")
        with closing(sqlite3.connect(path)) as writer:
            writer.execute("PRAGMA wal_autocheckpoint=0")
            for state in ("unknown", "delivered"):
                with writer:
                    writer.execute("UPDATE deliveries SET status=?", (state,))
                before = self.inventory()
                self.assertTrue(os.access(path, os.W_OK))
                self.assertIn("delivery.sqlite-shm", before)
                result = collect(self.journal, reg, source, observed_at=STAMP)
                self.assertEqual((result.status, result.emitted), ("available", 1), result)
                self.assertEqual(self.events()[-1]["payload"]["state"], state)
                self.assertEqual(self.inventory(), before)

    def test_foreign_authoritative_database_is_refused_before_writable_open(self):
        foreign_directory = self.journal.parent / "foreign"
        foreign = foreign_directory / "delivery.sqlite"
        delivery.enqueue(foreign, message_id="message-one", transport="fixture",
                         payload={}, now=1700000000)
        def inventory():
            return {p.name: (p.stat().st_ino, p.stat().st_mode, p.read_bytes())
                    for p in foreign_directory.iterdir()}

        before = inventory()
        reg = Registration("tasks", "F003", "device", "project")
        source = SqliteSource(self.source / "tasks.sqlite", "F003", "project", "device", "tasks")
        result = collect(foreign, reg, source, observed_at=STAMP)
        self.assertEqual((result.status, result.error), ("unavailable", "denied"))
        self.assertEqual(inventory(), before)

    def test_delivery_native_identity_and_project_binding(self):
        path = self.source / "delivery.sqlite"
        legacy = "msg:legacy.1"
        delivery.enqueue(path, message_id=legacy, transport="fixture", project_id="project",
                         payload={}, now=1700000000)
        delivery.enqueue(path, message_id="no-project", transport="fixture",
                         payload={}, now=1700000000)
        with self.assertRaises(delivery.DeliveryError):
            delivery.enqueue(path, message_id=legacy, transport="fixture",
                             project_id="other", payload={}, now=1700000000)
        self.freeze(path)
        wire_id = opaque_source_id("F002", legacy)
        for project, emitted in (("other", 0), ("project", 1)):
            reg = Registration(project, "F002", "device", project,
                               message_ids=frozenset({wire_id, "no-project"}))
            source = SqliteSource(path, "F002", project, "device", project)
            result = collect(self.journal, reg, source, observed_at=STAMP)
            self.assertEqual((result.status, result.emitted), ("available", emitted), result)
            with closing(sqlite3.connect(self.journal)) as db:
                cursor = db.execute("SELECT cursor FROM streams WHERE stream=?", (project,)).fetchone()[0]
            self.assertTrue(cursor.endswith(":end:2"), cursor)
        self.assertEqual(self.events()[0]["payload"]["message_id"], wire_id)
        self.assertNotIn(legacy.encode(), self.journal.read_bytes())

    def test_replaced_source_preserves_cursor_and_original_events(self):
        path = self.source / "delivery.sqlite"
        delivery.enqueue(path, message_id="message-one", transport="fixture", project_id="project",
                         payload={}, now=1700000000)
        self.freeze(path)
        reg = Registration("messages", "F002", "device", "project",
                           message_ids=frozenset({"message-one"}))
        source = SqliteSource(path, "F002", "project", "device", "messages")
        self.assertEqual(collect(self.journal, reg, source, observed_at=STAMP).emitted, 1)
        before = self.journal.read_bytes()
        self.source.chmod(0o700)
        replacement = self.source / "replacement"
        shutil.copy2(path, replacement)
        self.assertNotEqual(replacement.stat().st_ino, path.stat().st_ino)
        replacement.replace(path)
        self.source.chmod(0o500)
        result = collect(self.journal, reg, source, observed_at=STAMP)
        self.assertEqual((result.status, result.error), ("unavailable", "conflict"))
        self.assertEqual(self.journal.read_bytes(), before)
