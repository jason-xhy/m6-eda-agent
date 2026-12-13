"""Exercise F003 owner commits through normal writes and local export."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest

from f006_export.envelope import Registration, decode, digest
from f006_export.journal import collect
from mac_companion import supervisor
from mac_companion.f006_local_anchor import LocalAnchor
from mac_companion.f006_sources import SqliteSource
from mac_companion.f006_supervisor_checkpoint import OwnedLedger
from mac_companion.f006_supervisor_local import LocalSupervisorExport
from mac_companion.f006_supervisor_owner import enroll, reconcile, record_stage
from tests.blackbox.test_f006_owner_composition import STAMP, readable_f003_fixture
from tests.test_mac_companion_supervisor import fixture_reports


STAGES = frozenset({"requirements", "design", "testing"})


class SupervisorLocalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("source", "authority", "export"):
            (self.root / name).mkdir(mode=0o700)
        self.path = self.root / "source" / "tasks.sqlite"
        self.authority = LocalAnchor(self.root / "authority")
        self.anchor_db = self.authority.directory / "owner.sqlite"
        self.journal = self.root / "export" / "journal.sqlite"
        self.owner = OwnedLedger(self.path, self.authority)
        self.export = LocalSupervisorExport(self.owner, self.journal)
        enroll(self.owner)

    def _create(self, name="task"):
        return supervisor.create_task(
            self.owner, task_id=name, project_id="project", kind="engineering",
            title="fixture", objective="fixture", acceptance_criteria=["fixture"], now=1700000000,
        )

    def _start(self):
        self._create()
        return supervisor.claim_next(self.owner, builder_id="builder", workspace_id="workspace",
                                     now=1700000001)

    def _stage(self, name="design"):
        return record_stage(
            self.owner, task_id="task", attempt=1, stage=name, now=1700000010,
            policy=lambda project: ("requirements", STAGES),
        )

    def _offline_image(self):
        # With no live connections, create a stable image without needing any
        # reader-side WAL/SHM creation in the confined subprocess.
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA journal_mode=DELETE")
        return self.path.read_bytes()

    def _collect(self, *, stage=False):
        self._offline_image()
        registration = Registration("stages" if stage else "tasks", "F003", "device",
                                    "project", task_ids=frozenset({"task", "task-two"}),
                                    stages=STAGES)
        with readable_f003_fixture(self.path):
            return self.export.collect(registration, observed_at=STAMP, stages_only=stage)

    def _rows(self, stream):
        with closing(sqlite3.connect(self.journal)) as db:
            rows = db.execute("""SELECT sequence,envelope,envelope_sha256 FROM events
                                 WHERE stream=? ORDER BY sequence""", (stream,)).fetchall()
        for count, (sequence, raw, expected) in enumerate(rows, 1):
            self.assertEqual(sequence, count)
            self.assertEqual(digest(raw), expected)
        return [decode(raw) for _, raw, _ in rows]

    def _cold_reconcile(self):
        subprocess.run([sys.executable, "-B", "-m", "tests.blackbox.test_f006_supervisor_local", str(self.path),
                        str(self.authority.directory)], check=True, timeout=10)
        self.owner = OwnedLedger(self.path, LocalAnchor(self.authority.directory))
        self.export = LocalSupervisorExport(self.owner, self.journal)

    def test_lifecycle_and_stage_use_the_same_owner_as_export(self):
        baseline = self.authority.current()
        self.assertEqual(self._create()["status"], "ready")
        self.assertNotEqual(self.authority.current(), baseline)
        self.assertEqual(self._collect().emitted, 1)
        self.assertEqual(supervisor.claim_next(self.owner, builder_id="builder",
                                               workspace_id="workspace", now=1700000001)["status"],
                         "running")
        self.assertEqual(self._collect().emitted, 1)
        self._stage()
        self.assertEqual(self._collect(stage=True).emitted, 1)
        candidate = "a" * 40
        supervisor.submit_for_evaluation(
            self.owner, task_id="task", builder_id="builder",
            evidence=fixture_reports(1, commit=candidate), now=1700000011,
        )
        self._stage("testing")
        self.assertEqual(self._collect().emitted, 1)
        self.assertEqual(self._collect(stage=True).emitted, 1)
        self.assertEqual([(row["attempt"], row["payload"]["state"], row["candidate_commit"])
                          for row in self._rows("tasks")],
                         [(0, "ready", None), (1, "running", None),
                          (1, "awaiting_evaluation", candidate)])
        self.assertEqual([(row["attempt"], row["payload"], row["candidate_commit"])
                          for row in self._rows("stages")],
                         [(1, {"previous_stage": "requirements", "stage": "design"}, None),
                          (1, {"previous_stage": "design", "stage": "testing"}, candidate)])
        with self.assertRaisesRegex(supervisor.SupervisorError, "owner binding"):
            supervisor.cancel_task(self.path, task_id="task", actor_id="owner")
        registration = Registration("raw", "F003", "device", "project",
                                    task_ids=frozenset({"task"}))
        self._offline_image()
        with readable_f003_fixture(self.path):
            self.assertEqual(collect(self.journal, registration, SqliteSource(
                self.path, "F003", "project", "device", "raw"), observed_at=STAMP).error, "denied")

    def test_source_commit_failure_recovers_predecessor_after_restart(self):
        self._start()
        self.assertEqual(self._collect(stage=True).emitted, 0)
        before = self.journal.read_bytes()
        previous = self.authority.current()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE injection_parent(id INTEGER PRIMARY KEY);
                CREATE TABLE injection_child(parent INTEGER REFERENCES injection_parent(id)
                    DEFERRABLE INITIALLY DEFERRED);
                CREATE TRIGGER fail_stage AFTER INSERT ON export_stages
                BEGIN INSERT INTO injection_child VALUES (1); END;
            """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "FOREIGN KEY"):
            self._stage()
        self.assertIsNone(self.authority.current())
        self.assertEqual(self._collect(stage=True).status, "unavailable")
        self.assertEqual(self.journal.read_bytes(), before)
        self._cold_reconcile()
        self.assertEqual(self.authority.current(), previous)
        self.assertEqual(self._collect(stage=True).emitted, 0)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DROP TRIGGER fail_stage")
        self._stage()
        self.assertEqual(self._collect(stage=True).emitted, 1)

    def test_unknown_confirmation_recovers_actual_commit_after_restart(self):
        self._start()
        self.assertEqual(self._collect(stage=True).emitted, 0)
        before = self.journal.read_bytes()
        previous = self.authority.current()
        with closing(sqlite3.connect(self.anchor_db)) as db, db:
            db.execute("""CREATE TRIGGER fail_confirm BEFORE UPDATE OF current ON anchor
                          WHEN OLD.pending IS NOT NULL
                          BEGIN SELECT RAISE(ABORT, 'fixture confirmation failure'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "confirmation failure"):
            self._stage()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT stage FROM export_stages").fetchall(), [("design",)])
        self.assertIsNone(self.authority.current())
        self.assertEqual(self._collect(stage=True).status, "unavailable")
        self.assertEqual(self.journal.read_bytes(), before)
        with closing(sqlite3.connect(self.anchor_db)) as db, db:
            db.execute("DROP TRIGGER fail_confirm")
        self._cold_reconcile()
        self.assertNotEqual(self.authority.current(), previous)
        self.assertEqual(self._collect(stage=True).emitted, 1)
        self.assertEqual(self._collect(stage=True).emitted, 0)

    def test_concurrent_owner_writes_commit_and_same_inode_old_image_is_refused(self):
        barrier = threading.Barrier(2)

        def create(name):
            barrier.wait(timeout=5)
            return self._create(name)

        with ThreadPoolExecutor(max_workers=2) as pool:
            writes = [pool.submit(create, name) for name in ("task", "task-two")]
            self.assertEqual([item.result(timeout=10)["status"] for item in writes],
                             ["ready", "ready"])
        self.assertEqual(self._collect().emitted, 2)
        before = self.journal.read_bytes()
        old = self._offline_image()
        previous = self.authority.current()
        supervisor.record_worker_heartbeat(self.owner, worker="daemon-a", phase="idle",
                                           now=1700000010)
        latest = self.authority.current()
        self.assertNotEqual(latest, previous)
        self.assertEqual(self._collect().emitted, 0)
        self.assertEqual(self.journal.read_bytes(), before)
        inode = self.path.stat().st_ino
        self.path.write_bytes(old)
        self.assertEqual(self.path.stat().st_ino, inode)
        self.assertEqual(self._collect().error, "conflict")
        with self.assertRaisesRegex(ValueError, "unrecognized"):
            reconcile(self.owner)
        with self.assertRaisesRegex(supervisor.SupervisorError, "inconsistent"):
            self._create("old-image-write")
        self.assertEqual(self.authority.current(), latest)
        self.assertEqual(self.journal.read_bytes(), before)


if __name__ == "__main__":
    reconcile(OwnedLedger(Path(sys.argv[1]), LocalAnchor(Path(sys.argv[2]))))
