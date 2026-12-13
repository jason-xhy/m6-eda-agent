import json
import unittest
from datetime import datetime, timedelta, timezone

from mac_companion.protocol import TaskError
from mac_companion.update_manifest import validate_update_manifest


def update_manifest(**overrides):
    now = datetime.now(timezone.utc)
    data = {
        "schema_version": "1",
        "release_id": "companion-0.2.0",
        "target": "macos-arm64",
        "artifact": "companion-0.2.0.tar.gz",
        "artifact_sha256": "a" * 64,
        "signature": "companion-0.2.0.sig",
        "min_updater_version": "0.1.0",
        "from_versions": ["0.1.0"],
        "healthcheck": "companion.selftest",
        "created_at": (now - timedelta(minutes=1)).isoformat(),
        "expires_at": (now + timedelta(hours=1)).isoformat(),
    }
    data.update(overrides)
    return json.dumps(data).encode()


class UpdateManifestTests(unittest.TestCase):
    def test_accepts_compatible_manifest_metadata(self):
        data, digest = validate_update_manifest(
            update_manifest(), platform="macos-arm64", current_version="0.1.0"
        )
        self.assertEqual(data["release_id"], "companion-0.2.0")
        self.assertEqual(len(digest), 64)

    def test_rejects_wrong_platform(self):
        with self.assertRaisesRegex(TaskError, "platform"):
            validate_update_manifest(update_manifest(), platform="macos-x64", current_version="0.1.0")

    def test_rejects_incompatible_version(self):
        with self.assertRaisesRegex(TaskError, "compatible"):
            validate_update_manifest(update_manifest(), platform="macos-arm64", current_version="0.0.9")

    def test_rejects_path_traversal_filename(self):
        with self.assertRaises(TaskError):
            validate_update_manifest(update_manifest(artifact="../payload.tar.gz"),
                                     platform="macos-arm64", current_version="0.1.0")

    def test_rejects_bad_digest(self):
        with self.assertRaises(TaskError):
            validate_update_manifest(update_manifest(artifact_sha256="not-a-hash"),
                                     platform="macos-arm64", current_version="0.1.0")

    def test_rejects_expired_release(self):
        expired = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        with self.assertRaisesRegex(TaskError, "not currently valid"):
            validate_update_manifest(update_manifest(expires_at=expired),
                                     platform="macos-arm64", current_version="0.1.0")

    def test_rejects_unknown_healthcheck(self):
        with self.assertRaises(TaskError):
            validate_update_manifest(update_manifest(healthcheck="shell.command"),
                                     platform="macos-arm64", current_version="0.1.0")
