from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from f006_export.envelope import InvalidEvent, Registration, canonical, digest, validate
from f006_export.journal import (
    CompleteStream, Observation, Page, RepairGrant, Unavailable, collect, read_originals,
)


STAMP = "2026-12-10T01:20:02Z"
SCOPE = Registration("stream-001", "F003", "device-001", "project-001",
                     task_ids=frozenset({"task-001"}), stages=frozenset({"requirements", "design"}))


class FixtureSource:
    def validate_destination(self, destination):
        pass

    def read_page(self, scope, cursor, limit):
        latest = "2026-12-10T01:20:03Z" if cursor else "2026-12-10T01:20:00Z"
        state = "running" if cursor else "ready"
        record = Observation("task-001", "task.lifecycle_observed", latest, {"state": state},
                             task_id="task-001", attempt=int(bool(cursor)))
        return Page((record,), "next" if cursor is None else "last", True)


class ExportInternalsTests(unittest.TestCase):
    def test_scoped_cursor_failure_rolls_back_and_revoked_grants_skip_io(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "journal"
            other = replace(SCOPE, project="project-002")
            projects = frozenset({SCOPE.project, other.project})
            stream = CompleteStream(SCOPE.stream, SCOPE.device, SCOPE.system, projects)

            def run(scope):
                return collect(path, scope, FixtureSource(), observed_at=STAMP,
                               complete_stream=stream)

            self.assertEqual(run(SCOPE).emitted, 1)
            with closing(sqlite3.connect(path)) as db:
                db.execute("""CREATE TRIGGER abort_sequence BEFORE UPDATE ON streams
                              BEGIN SELECT RAISE(ABORT, 'fixture'); END""")
                before = path.read_bytes()
                self.assertEqual(run(other).error, "journal")
                self.assertEqual(path.read_bytes(), before)
                db.execute("DROP TRIGGER abort_sequence")
                self.assertEqual(run(other).emitted, 1)
                self.assertEqual(run(SCOPE).emitted, 1)
                self.assertEqual(db.execute("SELECT sequence,project FROM events ORDER BY sequence"
                                            ).fetchall(), [
                    (1, SCOPE.project), (2, other.project), (3, SCOPE.project),
                ])

            class Registry:
                granted = frozenset({SCOPE.project})
                registered = projects

                def current_grant(self, principal, stream):
                    return RepairGrant(True, self.registered, self.granted)

            registry = Registry()
            with patch("f006_export.journal._journal_path") as lookup, patch(
                    "f006_export.journal.sqlite3.connect") as connect:
                for grants in (registry.granted, frozenset()):
                    registry.granted = grants
                    with self.assertRaisesRegex(Unavailable, "^denied$"):
                        read_originals(path, registry, "repair", SCOPE.stream, 2, 2)
                lookup.assert_not_called()
                connect.assert_not_called()
            # Registry drift cannot authorize a subset of a persisted complete stream.
            registry.registered = registry.granted = frozenset({SCOPE.project})
            with self.assertRaisesRegex(Unavailable, "^denied$"):
                read_originals(path, registry, "repair", SCOPE.stream, 1, 1)

    def test_contract_vector_and_schema_failures(self):
        payload = {"previous_stage": "requirements", "stage": "design"}
        event = {
            "schema_version": "1", "event_id": "evt-001", "event_type": "task.stage_changed",
            "source": SCOPE.source, "source_stream_id": SCOPE.stream, "source_sequence": 123,
            "occurred_at": "2026-12-10T01:20:00Z", "observed_at": STAMP,
            "project_id": SCOPE.project, "task_id": "task-001", "attempt": 1,
            "candidate_commit": None, "payload": payload, "payload_sha256": digest(canonical(payload)),
            "visibility": "owner_private", "evidence_refs": [],
        }
        raw = canonical(event)
        self.assertEqual(digest(validate(raw, SCOPE)),
                         "c32b504822eda281ad941da5cf580bbe9700854de1d24d9812b7346d3fce71b2")
        for case, invalid in {
            "duplicate": b'{"schema_version":"1",' + raw[1:],
            "scope": canonical({**event, "project_id": "other"}),
            "version": canonical({**event, "schema_version": "2"}),
            "float": raw.replace(b"123", b"1.23e2"),
            "negative": canonical({**event, "source_sequence": -1}),
            "bool": canonical({**event, "source_sequence": True}),
            "zero-stage": canonical({**event, "attempt": 0}),
            "date": canonical({**event, "observed_at": "2026-02-29T00:00:00Z"}),
            "digest": canonical({**event, "payload_sha256": "0" * 64}),
            "private-field": canonical({**event, "payload": {**payload, "summary": "/private/secret"}}),
            "evidence": canonical({**event, "evidence_refs": ["not-mapped"]}),
            "oversize": raw + b" " * 16384,
            "bom": b"\xef\xbb\xbf" + raw,
        }.items():
            with self.subTest(case=case), self.assertRaises(InvalidEvent):
                validate(invalid, SCOPE)

    def test_cursor_update_failure_rolls_back_event_and_next_sequence(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "journal"
            self.assertEqual(collect(path, SCOPE, FixtureSource(), observed_at=STAMP).emitted, 1)
            with closing(sqlite3.connect(path)) as db:
                db.execute("""CREATE TRIGGER abort_cursor BEFORE UPDATE ON streams
                              BEGIN SELECT RAISE(ABORT, 'fixture'); END""")
                failed = collect(path, SCOPE, FixtureSource(), observed_at=STAMP)
                self.assertEqual((failed.status, failed.error), ("unavailable", "journal"))
                self.assertEqual(db.execute("SELECT cursor, sequence FROM streams").fetchall(), [("next", 1)])
                self.assertEqual(db.execute("SELECT sequence FROM events").fetchall(), [(1,)])
                db.execute("DROP TRIGGER abort_cursor")
                self.assertEqual(collect(path, SCOPE, FixtureSource(), observed_at=STAMP).emitted, 1)
                self.assertEqual(db.execute("SELECT cursor, sequence FROM streams").fetchall(), [("last", 2)])
                self.assertEqual(db.execute("SELECT sequence FROM events ORDER BY sequence").fetchall(), [(1,), (2,)])
                self.assertEqual(collect(path, SCOPE, FixtureSource(), observed_at=STAMP).emitted, 0)
