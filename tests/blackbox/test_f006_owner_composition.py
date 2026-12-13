import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager
import os
from pathlib import Path
import sys

from f006_export.envelope import Registration, decode
from f006_export.journal import RepairGrant, Unavailable, collect, read_originals
from mac_companion import status_sync, supervisor, watchdog
from mac_companion.f006_sources import F003Source, SqliteSource, WatchdogSource
from mac_companion.f006_supervisor_owner import export_checkpoint, record_stage
from mac_companion.f006_watchdog_owner import WatchdogOwner
from tests.test_mac_companion_supervisor import fixture_reports


STAMP = "2026-12-11T01:00:00Z"


@contextmanager
def readable_f003_fixture(path):
    if sys.platform == "darwin":
        yield
        return
    if os.geteuid() == 0:
        raise unittest.SkipTest("root bypasses fixture filesystem permissions")
    path.chmod(0o400)
    path.parent.chmod(0o500)
    try:
        yield
    finally:
        path.parent.chmod(0o700)
        path.chmod(0o600)


class Anchor:
    def __init__(self):
        self.current = None
        self.reject = False

    def is_current(self, raw):
        return self.current == raw

    def commit(self, previous, raw, replace):
        if self.reject or self.current != previous:
            raise ValueError("anchor rejected")
        replace()
        self.current = raw


class OwnerCompositionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.owner_root = self.root / "owner"
        self.owner_root.mkdir(mode=0o700)
        self.journal = self.root / "journal.sqlite"

    def test_watchdog_v1_v2_commit_restart_and_membership(self):
        anchor = Anchor()
        members = frozenset({"worker"})
        owner = WatchdogOwner(self.owner_root, "device", "workers", "project", "owner",
                              members, anchor)
        reg = Registration("workers", "Watchdog", "device", "project", worker_ids=members)
        session = owner.start(1)
        source = WatchdogSource(self.owner_root, "device", "workers", "project",
                                session, 1, "owner", anchor.is_current, members)
        legacy = self.root / "runtime-status.json"
        manifest = self.owner_root / "manifest.json"
        baseline = manifest.read_bytes()
        worker = {"worker_id": "worker", "phase": "idle", "raw_freshness": "recent",
                  "heartbeat_at": STAMP}
        anchor.reject = True
        with self.assertRaisesRegex(ValueError, "anchor rejected"):
            owner.publish(session, STAMP, [worker])
        self.assertEqual(manifest.read_bytes(), baseline)
        self.assertEqual(collect(self.journal, reg, source, observed_at=STAMP).status, "unobserved")
        anchor.reject = False
        returned = watchdog.tick(self.owner_root / "tasks", self.owner_root / "deliveries", legacy,
                                 now=1700000000, publish_v2=lambda _: owner.publish(session, STAMP, [worker]))
        self.assertEqual(returned["schema_version"], "1")
        self.assertEqual(status_sync.validate_snapshot(legacy.read_bytes()), returned)
        self.assertEqual(collect(self.journal, reg, source, observed_at=STAMP).emitted, 1)
        before = self.journal.read_bytes()
        self.assertEqual(collect(self.journal, reg, source, observed_at=STAMP).emitted, 0)
        with self.assertRaisesRegex(ValueError, "membership"):
            owner.publish(session, STAMP, [{**worker, "worker_id": "outside"}])
        self.assertEqual(self.journal.read_bytes(), before)
        old_manifest = manifest.read_bytes()
        restarted = owner.start(2)
        fresh = WatchdogSource(self.owner_root, "device", "workers", "project",
                               restarted, 2, "owner", anchor.is_current, members)
        self.assertEqual(collect(self.journal, reg, fresh, observed_at=STAMP).status, "unobserved")
        manifest.write_bytes(old_manifest)
        self.assertEqual(collect(self.journal, reg, fresh, observed_at=STAMP).error, "denied")
        self.assertEqual(self.journal.read_bytes(), before)
        manifest.write_bytes(anchor.current)
        owner.publish(restarted, STAMP, [worker])
        self.assertEqual(collect(self.journal, reg, fresh, observed_at=STAMP).emitted, 1)

    def test_stage_candidate_and_same_inode_rollback(self):
        path = self.owner_root / "tasks.sqlite"
        supervisor.create_task(path, task_id="task", project_id="project", kind="engineering",
                               title="fixture", objective="fixture", acceptance_criteria=["fixture"])
        codes = frozenset({"implementation", "blackbox", "evaluation"})
        reg = Registration("stages", "F003", "device", "project",
                           task_ids=frozenset({"task"}), stages=codes)
        supervisor.claim_next(path, builder_id="builder", workspace_id="workspace")
        record_stage(path, task_id="task", attempt=1, stage="blackbox",
                     policy=lambda _: ("implementation", codes), now=1700000000)
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=DELETE")
        old = path.read_bytes()
        supervisor.submit_for_evaluation(path, task_id="task", builder_id="builder",
                                         evidence=fixture_reports())
        record_stage(path, task_id="task", attempt=1, stage="evaluation",
                     policy=lambda _: ("implementation", codes), now=1700000001)
        checkpoint = export_checkpoint(path)
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA journal_mode=DELETE")
        source = F003Source(SqliteSource(path, "F003", "project", "device", "stages", stages_only=True),
                            lambda: checkpoint)
        lifecycle_reg = Registration("tasks", "F003", "device", "project",
                                     task_ids=frozenset({"task"}))
        lifecycle = F003Source(SqliteSource(path, "F003", "project", "device", "tasks"),
                               lambda: checkpoint)
        current = path.read_bytes()
        with readable_f003_fixture(path):
            self.assertEqual(collect(self.journal, reg, source, observed_at=STAMP).emitted, 2)
        self.assertEqual(path.read_bytes(), current)
        with closing(sqlite3.connect(self.journal)) as db:
            events = [decode(raw) for raw, in db.execute("SELECT envelope FROM events ORDER BY sequence")]
        self.assertEqual([(e["attempt"], e["payload"], e["candidate_commit"]) for e in events], [
            (1, {"previous_stage": "implementation", "stage": "blackbox"}, None),
            (1, {"previous_stage": "blackbox", "stage": "evaluation"}, "a" * 40),
        ])
        with readable_f003_fixture(path):
            self.assertEqual(collect(self.journal, lifecycle_reg, lifecycle, observed_at=STAMP).emitted, 1)
        before = self.journal.read_bytes()
        inode = path.stat().st_ino
        path.write_bytes(old)
        self.assertEqual(path.stat().st_ino, inode)
        with readable_f003_fixture(path):
            self.assertEqual(collect(self.journal, reg, source, observed_at=STAMP).error, "conflict")
            self.assertEqual(collect(self.journal, lifecycle_reg, lifecycle, observed_at=STAMP).error,
                             "conflict")
        self.assertEqual(self.journal.read_bytes(), before)
        self.assertEqual(path.read_bytes(), old)

    def test_retained_originals_current_full_scope_and_revocation(self):
        anchor = Anchor()
        members = frozenset({"worker"})
        owner = WatchdogOwner(self.owner_root, "device", "workers", "project", "owner",
                              members, anchor)
        session = owner.start(1)
        owner.publish(session, STAMP, [{"worker_id": "worker", "phase": "idle",
                                      "raw_freshness": "recent", "heartbeat_at": STAMP}])
        source = WatchdogSource(self.owner_root, "device", "workers", "project", session,
                                1, "owner", anchor.is_current, members)
        registration = Registration("workers", "Watchdog", "device", "project", worker_ids=members)
        self.assertEqual(collect(self.journal, registration, source, observed_at=STAMP).emitted, 1)

        class Registry:
            grants = frozenset({"project"})

            def current_grant(self, principal, stream):
                if (principal, stream) == ("repair", "workers"):
                    return RepairGrant(True, frozenset({"project", "registered"}), self.grants)

        registry = Registry()
        before = self.journal.read_bytes()
        with self.assertRaisesRegex(Unavailable, "^denied$"):
            read_originals(self.journal, registry, "repair", "workers", 1, 1)
        registry.grants |= {"registered"}
        original, = read_originals(self.journal, registry, "repair", "workers", 1, 1)
        with closing(sqlite3.connect(self.journal)) as db:
            self.assertEqual((original.sequence, original.envelope, original.sha256),
                             db.execute("SELECT sequence,envelope,envelope_sha256 FROM events").fetchone())
        with self.assertRaisesRegex(Unavailable, "^missing$"):
            read_originals(self.journal, registry, "repair", "workers", 1, 2)
        registry.grants = frozenset()
        with self.assertRaisesRegex(Unavailable, "^denied$"):
            read_originals(self.journal, registry, "repair", "workers", 1, 101)
        self.assertEqual(self.journal.read_bytes(), before)
