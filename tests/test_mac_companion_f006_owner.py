import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from f006_export.envelope import Registration
from f006_export.journal import Observation, Page, RepairGrant, Unavailable, collect, read_originals
from mac_companion.f006_sources import F003Source, SqliteSource


STAMP = "2026-12-11T01:00:00Z"


class OwnerBoundaryTests(unittest.TestCase):
    def test_denied_repair_never_opens_or_queries_journal(self):
        authority = Mock()
        with patch("f006_export.journal._journal_path") as path_lookup:
            for grant in (None, RepairGrant(False, frozenset({"p"}), frozenset({"p"})),
                          RepairGrant(True, frozenset(), frozenset()),
                          RepairGrant(True, frozenset({"p", "q"}), frozenset({"p"}))):
                with self.subTest(grant=grant):
                    authority.current_grant.return_value = grant
                    with self.assertRaisesRegex(Unavailable, "^denied$"):
                        read_originals(Path("unused"), authority, "repair", "stream", -1, 1000)
            path_lookup.assert_not_called()

    def test_checkpoint_change_during_read_discards_page(self):
        authority = Mock(side_effect=["a" * 64, "b" * 64])
        reg = Registration("stream", "F003", "device", "project")
        source = F003Source(SqliteSource(Path("unused"), "F003", "project", "device", "stream"), authority)
        with patch.object(SqliteSource, "read_page", return_value=Page((), "next", True)):
            with self.assertRaisesRegex(Unavailable, "^conflict$"):
                source.read_page(reg, "prior", 10)
        self.assertEqual(authority.call_count, 2)

    def test_integrity_failure_and_partial_append_rollback(self):
        authority = Mock()
        authority.current_grant.return_value = RepairGrant(True, frozenset({"project"}), frozenset({"project"}))
        reg = Registration("stream", "Watchdog", "device", "project", worker_ids=frozenset({"worker"}))
        valid = Observation("first", "worker.observed", STAMP,
                            {"worker_id": "worker", "phase": "idle", "raw_freshness": "recent",
                             "heartbeat_at": STAMP})
        invalid = Observation("second", "worker.observed", STAMP, {"worker_id": "worker"})
        source = Mock()
        with tempfile.TemporaryDirectory() as directory:
            journal = Path(directory) / "journal.sqlite"
            source.read_page.return_value = Page((valid, invalid), "next", True)
            self.assertEqual(collect(journal, reg, source, observed_at=STAMP).error, "invalid_projection")
            with closing(sqlite3.connect(journal)) as db:
                for table in ("streams", "events", "latest"):
                    self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone(), (0,))
            source.read_page.return_value = Page((valid,), "next", True)
            self.assertEqual(collect(journal, reg, source, observed_at=STAMP).emitted, 1)
            with closing(sqlite3.connect(journal)) as db, db:
                db.execute("UPDATE events SET envelope_sha256=?", ("0" * 64,))
            before = journal.read_bytes()
            with self.assertRaisesRegex(Unavailable, "^conflict$"):
                read_originals(journal, authority, "repair", "stream", 1, 1)
            self.assertEqual(journal.read_bytes(), before)
