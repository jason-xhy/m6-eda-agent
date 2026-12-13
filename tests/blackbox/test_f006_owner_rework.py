"""Offline tests through Watchdog, F003 and the retained journal."""

from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from f006_export.envelope import Registration, decode
from f006_export.journal import CompleteStream, RepairGrant, Unavailable, collect, read_originals
from mac_companion import status_sync, supervisor
from mac_companion.f006_local_anchor import LocalAnchor
from mac_companion.f006_sources import F003Source, SqliteSource, WatchdogSource
from mac_companion.f006_supervisor_owner import advance_checkpoint
from tests.blackbox.test_f006_owner_composition import readable_f003_fixture


STAMP = "2026-12-11T01:00:00Z"


class OwnerReworkTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name in ("source", "publication", "authority", "export"):
            (self.root / name).mkdir(mode=0o700)
        self.tasks = self.root / "source" / "tasks.sqlite"
        self.ledger = self.root / "export" / "journal.sqlite"
        self.anchor = LocalAnchor(self.root / "authority")

    def test_watchdog_cli_current_scan_and_public_subset(self):
        publication = self.root / "publication"
        config = self.root / "watchdog.json"
        config.write_text(json.dumps({
            "publication": str(publication), "authority": str(self.anchor.directory),
            "device": "device", "stream": "workers", "project": "project-a", "publisher": "owner",
            "members": ["daemon-a", "daemon-b"],
        }))
        heartbeat = 1700000000
        supervisor.record_worker_heartbeat(self.tasks, worker="daemon-a", phase="idle", now=heartbeat)
        supervisor.record_worker_heartbeat(self.tasks, worker="daemon-b", phase="polling",
                                           now=heartbeat + 1)
        status = self.root / "legacy.json"

        def scan():
            run = subprocess.run([
                sys.executable, "-B", "-m", "mac_companion.watchdog", "--once",
                "--supervisor-db", str(self.tasks), "--delivery-db",
                str(self.tasks.with_name("delivery.sqlite")), "--status-file", str(status),
                "--f006-local-config", str(config),
            ], capture_output=True, text=True, check=True, timeout=10)
            legacy = status_sync.validate_snapshot(status.read_bytes())
            self.assertEqual(legacy, json.loads(run.stdout))
            raw = (publication / "manifest.json").read_bytes()
            self.assertTrue(self.anchor.is_current(raw))
            return legacy, decode(raw)

        legacy, first = scan()
        members = frozenset({"daemon-a", "daemon-b"})
        scope = Registration("workers", "Watchdog", "device", "project-a",
                             worker_ids=frozenset({"daemon-a"}))
        reader = WatchdogSource(publication, "device", "workers", "project-a", first["session"],
                                first["epoch"], "owner", self.anchor.is_current, members)
        snapshot = reader.read_snapshot(scope)
        self.assertEqual(snapshot["scan_at"], datetime.fromtimestamp(
            int(legacy["observed_at"]), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.assertEqual(snapshot["workers"], [{
            "worker_id": "daemon-a", "phase": "idle",
            "raw_freshness": legacy["workers"]["daemon-a"]["freshness"],
            "heartbeat_at": "2023-11-14T22:13:20Z",
        }])
        self.assertEqual([record.payload for record in reader.read_page(scope, None, 100).records],
                         snapshot["workers"])
        self.assertEqual(len(reader.read_snapshot(replace(scope, worker_ids=members))["workers"]), 2)
        self.assertEqual(reader.read_snapshot(replace(scope, worker_ids=frozenset()))["workers"], [])
        with self.assertRaisesRegex(Unavailable, "^denied$"):
            reader.read_snapshot(replace(scope, worker_ids=frozenset({"outsider"})))
        self.assertEqual(collect(self.ledger, scope, reader, observed_at=STAMP).emitted, 1)
        _, second = scan()
        self.assertEqual(second["epoch"], first["epoch"] + 1)
        self.assertNotEqual(second["session"], first["session"])
        self.assertEqual(collect(self.ledger, scope, reader, observed_at=STAMP).error, "conflict")

    def _create(self, task, project):
        supervisor.create_task(self.tasks, task_id=task, project_id=project, kind="engineering",
                               title="fixture", objective="fixture", acceptance_criteria=["fixture"])

    def _checkpoint_db(self):
        with closing(sqlite3.connect(self.tasks)) as db:
            db.execute("PRAGMA journal_mode=DELETE")
        return self.tasks.read_bytes()

    def _collect_tasks(self, registration, source, **options):
        with readable_f003_fixture(self.tasks):
            return collect(self.ledger, registration, source, observed_at=STAMP, **options)

    def test_f003_startup_advance_and_projection_equivalent_restore(self):
        self._create("task", "project-a")
        scope = Registration("tasks", "F003", "device", "project-a", task_ids=frozenset({"task"}))
        raw_reader = SqliteSource(self.tasks, "F003", "project-a", "device", "tasks")
        with self.assertRaisesRegex(Unavailable, "^denied$"):
            F003Source.bind(raw_reader, self.anchor)
        initial = advance_checkpoint(self.tasks, self.anchor, previous=None)
        old = self._checkpoint_db()
        source = F003Source.bind(raw_reader, self.anchor)
        with self.assertRaisesRegex(Unavailable, "^denied$"):
            F003Source.bind(replace(raw_reader, path=self.tasks.with_name("other.sqlite")), self.anchor)
        self.assertEqual(self._collect_tasks(scope, source).emitted, 1)
        supervisor.claim_next(self.tasks, builder_id="builder", workspace_id="workspace")
        self._checkpoint_db()
        before = self.ledger.read_bytes()
        self.assertEqual(self._collect_tasks(scope, source).error, "conflict")
        self.assertEqual(self.ledger.read_bytes(), before)
        current = advance_checkpoint(self.tasks, self.anchor, previous=initial)
        self.assertNotEqual(current, initial)
        with self.assertRaisesRegex(ValueError, "predecessor"):
            advance_checkpoint(self.tasks, self.anchor, previous=initial)
        good = self._checkpoint_db()
        self.assertEqual(self._collect_tasks(scope, source).emitted, 1)
        before = self.ledger.read_bytes()
        inode = self.tasks.stat().st_ino
        self.tasks.write_bytes(old)
        self.assertEqual(self.tasks.stat().st_ino, inode)
        self.assertEqual(self._collect_tasks(scope, source).error, "conflict")
        stale_equivalent = good
        self.tasks.write_bytes(good)
        supervisor.record_worker_heartbeat(self.tasks, worker="daemon-a", phase="idle")
        self.assertNotEqual(stale_equivalent, self._checkpoint_db())
        self.tasks.write_bytes(stale_equivalent)
        cold = F003Source.bind(raw_reader, LocalAnchor(self.anchor.directory))
        self.assertEqual(self._collect_tasks(scope, cold).emitted, 0)
        self.assertEqual(cold.current_checkpoint(), current)
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_registered_complete_stream_retains_a_b_a(self):
        self._create("a-first", "project-a")
        self._create("b-task", "project-b")
        self._create("a-last", "project-a")
        advance_checkpoint(self.tasks, self.anchor, previous=None)
        self._checkpoint_db()
        scopes = frozenset({"project-a", "project-b"})
        stream = CompleteStream("tasks", "device", "F003", scopes)
        authority = LocalAnchor(self.anchor.directory)
        readers = {
            project: F003Source.bind(SqliteSource(self.tasks, "F003", project, "device", "tasks"),
                                     authority)
            for project in scopes
        }
        registrations = {
            "project-a": Registration("tasks", "F003", "device", "project-a",
                              task_ids=frozenset({"a-first", "a-last"})),
            "project-b": Registration("tasks", "F003", "device", "project-b", task_ids=frozenset({"b-task"})),
        }
        for project in ("project-a", "project-b", "project-b", "project-a", "project-a"):
            result = self._collect_tasks(registrations[project], readers[project],
                                         limit=1, complete_stream=stream)
            self.assertEqual(result.status, "available", result)
        with closing(sqlite3.connect(self.ledger)) as db:
            rows = db.execute("SELECT sequence,envelope,envelope_sha256 FROM events ORDER BY sequence"
                              ).fetchall()
        self.assertEqual([(sequence, decode(raw)["project_id"], decode(raw)["task_id"])
                          for sequence, raw, _ in rows],
                         [(1, "project-a", "a-first"), (2, "project-b", "b-task"), (3, "project-a", "a-last")])

        class Registry:
            grants = {"full": scopes, "partial": frozenset({"project-a"})}

            def current_grant(self, principal, stream_id):
                if stream_id == stream.stream and principal in self.grants:
                    return RepairGrant(True, scopes, self.grants[principal])

        registry = Registry()
        before = self.ledger.read_bytes()
        originals = read_originals(self.ledger, registry, "full", "tasks", 1, 3)
        self.assertEqual([(item.sequence, item.envelope, item.sha256) for item in originals], rows)
        self.assertEqual(read_originals(self.ledger, registry, "full", "tasks", 2, 2), originals[1:2])
        for principal in ("partial", "full"):
            registry.grants["full"] = frozenset()
            with self.assertRaisesRegex(Unavailable, "^denied$"):
                read_originals(self.ledger, registry, principal, "tasks", 2, 2)
        self.assertEqual(collect(self.ledger, registrations["project-a"], readers["project-a"], observed_at=STAMP
                                 ).error, "conflict")
        self.assertEqual(self.ledger.read_bytes(), before)
