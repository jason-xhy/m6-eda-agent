import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from f006_export.envelope import Registration, decode
from f006_export.journal import collect
from mac_companion.f006_local_anchor import LocalAnchor
from mac_companion.f006_sources import WatchdogSource
from mac_companion.f006_watchdog_owner import WatchdogOwner


STAMP = "2026-12-11T01:00:00Z"
WORKERS = [{"worker_id": "daemon-a", "phase": "idle", "raw_freshness": "recent",
            "heartbeat_at": STAMP}]


class LocalAnchorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.publication = self.root / "publication"
        self.publication.mkdir(mode=0o700)
        authority = self.root / "authority"
        authority.mkdir(mode=0o700)
        self.anchor = LocalAnchor(authority)
        members = frozenset({"daemon-a"})
        self.owner = WatchdogOwner(self.publication, "device", "workers", "project", "owner",
                                   members, self.anchor)
        self.session = self.owner.start()
        self.manifest = self.publication / "manifest.json"
        self.reader = WatchdogSource(self.publication, "device", "workers", "project",
                                     self.session, 1, "owner", self.anchor.is_current, members)
        self.scope = Registration("workers", "Watchdog", "device", "project", worker_ids=members)
        self.ledger = self.root / "journal.sqlite"
        self.owner.publish(self.session, STAMP, WORKERS)
        self.assertEqual(self.collect().emitted, 1)

    def test_checkpoint_pending_pair_and_conflicting_predecessor(self):
        directory = self.root / "f003-authority"
        directory.mkdir(mode=0o700)
        anchor = LocalAnchor(directory)
        anchor.advance(None, "previous")

        def interrupt():
            self.assertIsNone(anchor.current())
            raise OSError("source commit interrupted")

        with self.assertRaisesRegex(OSError, "source commit interrupted"):
            anchor.commit("previous", "candidate", interrupt)
        with self.assertRaisesRegex(ValueError, "predecessor conflict"):
            anchor.commit("previous", "other", lambda: self.fail("published a competing write"))
        with self.assertRaisesRegex(ValueError, "unrecognized"):
            anchor.reconcile_value("older")
        self.assertIsNone(anchor.current())
        anchor.reconcile_value("previous")
        self.assertEqual(anchor.current(), "previous")

    def collect(self):
        return collect(self.ledger, self.scope, self.reader, observed_at=STAMP)

    def test_pending_recovery_before_and_after_manifest_replace(self):
        original_replace = os.replace
        for replaced in (False, True):
            with self.subTest(replaced=replaced):
                original = self.manifest.read_bytes()
                journal = self.ledger.read_bytes()

                def fail_around_replace(source, target):
                    self.assertEqual(target, self.manifest)
                    if replaced:
                        original_replace(source, target)
                    raise OSError("interrupted owner commit")

                with patch("mac_companion.f006_watchdog_owner.os.replace", fail_around_replace):
                    with self.assertRaisesRegex(OSError, "interrupted"):
                        self.owner.publish(self.session, STAMP, WORKERS)
                actual = self.manifest.read_bytes()
                self.assertEqual(actual != original, replaced)
                reopened = LocalAnchor(self.anchor.directory)
                self.assertIsNone(reopened.current())
                self.assertEqual(self.collect().error, "denied")
                self.assertEqual(self.ledger.read_bytes(), journal)
                reopened.reconcile(self.publication)
                self.assertEqual(reopened.current(), actual)
                self.assertEqual(self.collect().emitted, int(replaced))
        self.assertEqual(decode(self.manifest.read_bytes())["scan"]["generation"], 2)

    def test_pending_recovery_refuses_unrecognized_manifest(self):
        original = self.manifest.read_bytes()
        with patch("mac_companion.f006_watchdog_owner.os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                self.owner.publish(self.session, STAMP, WORKERS)
        self.manifest.write_bytes(b"unknown")
        with self.assertRaisesRegex(ValueError, "unrecognized"):
            self.anchor.reconcile(self.publication)
        self.assertIsNone(self.anchor.current())
        self.manifest.write_bytes(original)
        self.anchor.reconcile(self.publication)
        self.assertTrue(self.anchor.is_current(original))

    def test_concurrent_writers_using_same_predecessor(self):
        barrier = threading.Barrier(2)
        commit = LocalAnchor.commit

        def simultaneous(anchor, previous, manifest, replace):
            barrier.wait(timeout=5)
            commit(anchor, previous, manifest, replace)

        def publish(phase):
            try:
                self.owner.publish(self.session, STAMP, [{**WORKERS[0], "phase": phase}])
            except ValueError as exc:
                return str(exc)
            return phase

        with patch.object(LocalAnchor, "commit", simultaneous), ThreadPoolExecutor(2) as pool:
            results = list(pool.map(publish, ("idle", "polling")))
        self.assertEqual(results.count("anchor predecessor conflict"), 1)
        accepted, = set(results) - {"anchor predecessor conflict"}
        self.assertEqual(decode(self.manifest.read_bytes())["scan"]["generation"], 2)
        self.assertEqual(self.reader.read_snapshot(self.scope)["workers"][0]["phase"], accepted)
        self.assertEqual(self.collect().emitted, 1)
