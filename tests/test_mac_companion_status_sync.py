import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from mac_companion.cloud_probe import REPO, ProbeError
from mac_companion.status_sync import STATUS_PATH, publish_snapshot
from mac_companion.watchdog import tick


class StatusSyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.path = root / "status.json"
        self.snapshot = tick(root / "tasks.db", root / "messages.db", self.path, now=100)
        self.raw = None
        self.private = True
        self.writes = []
        self.lose_ack = False
        self.conflict = False

    def digest(self):
        return hashlib.sha1(self.raw).hexdigest()

    def github(self, method, endpoint, body=None):
        if endpoint == "user":
            return {"login": "jason-xhy"}
        if endpoint == f"repos/{REPO}":
            return {"full_name": REPO, "private": self.private}
        if endpoint == f"repos/{REPO}/contents?ref=main":
            return [] if self.raw is None else [{"path": "status", "type": "dir"}]
        if endpoint == f"repos/{REPO}/contents/status?ref=main":
            return [{"path": STATUS_PATH, "type": "file", "sha": self.digest()}]
        if endpoint == f"repos/{REPO}/contents/{STATUS_PATH}?ref=main":
            return {"path": STATUS_PATH, "type": "file", "encoding": "base64",
                    "sha": self.digest(), "size": len(self.raw),
                    "content": base64.b64encode(self.raw).decode()}
        if method == "PUT" and endpoint == f"repos/{REPO}/contents/{STATUS_PATH}":
            self.writes.append(body)
            if self.raw is not None:
                assert body["sha"] == self.digest()
            else:
                assert "sha" not in body
            if not self.conflict:
                self.raw = base64.b64decode(body["content"])
            if self.lose_ack:
                raise ProbeError("lost acknowledgement")
            return {"commit": {"sha": "a" * 40}}
        raise AssertionError(endpoint)

    def publish(self, now=100):
        return publish_snapshot(self.path, github_call=self.github, now=now)

    def update(self, **fields):
        self.snapshot.update(fields)
        self.path.write_text(json.dumps(self.snapshot))

    def test_first_publish_verified_and_repeat_does_not_write(self):
        self.assertEqual(self.publish()["status"], "published")
        self.assertEqual(json.loads(self.raw), self.snapshot)
        self.assertEqual(self.publish()["status"], "unchanged")
        self.assertEqual(len(self.writes), 1)

    def test_lost_ack_reconciled_without_replaying_put(self):
        self.lose_ack = True
        self.assertEqual(self.publish()["status"], "published")
        self.assertEqual(len(self.writes), 1)

    def test_update_uses_expected_sha_and_refuses_old_observation(self):
        self.publish()
        previous = self.digest()
        self.update(observed_at=200)
        self.assertEqual(self.publish(now=200)["status"], "published")
        self.assertEqual(self.writes[-1]["sha"], previous)
        self.update(observed_at=150)
        with self.assertRaisesRegex(ProbeError, "newer or conflicting"):
            self.publish(now=200)
        self.assertEqual(len(self.writes), 2)

    def test_rejects_stale_local_snapshot_and_public_repository(self):
        with self.assertRaisesRegex(ProbeError, "stale"):
            self.publish(now=1000)
        self.private = False
        with self.assertRaisesRegex(ProbeError, "private"):
            self.publish()
        self.assertEqual(self.writes, [])

    def test_rejects_extra_fields_and_non_enum_strings_before_upload(self):
        self.update(private_prompt="do not publish")
        with self.assertRaisesRegex(ProbeError, "schema"):
            self.publish()
        del self.snapshot["private_prompt"]
        self.snapshot["workers"]["daemon-a"]["phase"] = "private path"
        self.path.write_text(json.dumps(self.snapshot))
        with self.assertRaises(ProbeError):
            self.publish()
        self.assertEqual(self.writes, [])

    def test_unverified_write_does_not_count_as_published(self):
        self.publish()
        self.update(observed_at=200)
        self.conflict = True
        self.lose_ack = True
        with self.assertRaisesRegex(ProbeError, "not verified"):
            self.publish(now=200)
        self.assertEqual(len(self.writes), 2)
