import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from importlib.util import find_spec
from pathlib import Path
from unittest import skipUnless

from mac_companion.protocol import TaskError
from mac_companion.update_manifest import canonical_manifest, verify_signed_manifest
from mac_companion.updater import stage_signed_update


def make_archive(entries=None):
    entries = entries or {"worker/companion.py": b"print('candidate')\n"}
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        for name, content in entries.items():
            info = tarfile.TarInfo(name)
            if content == tarfile.SYMTYPE:
                info.type = tarfile.SYMTYPE
                info.size = 0
                info.linkname = "../../outside"
                archive.addfile(info)
            elif isinstance(content, bytes):
                info.size = len(content)
                archive.addfile(info, io.BytesIO(content))
            else:
                raise AssertionError("unsupported test archive entry")
    return output.getvalue()


def manifest_for(artifact, **overrides):
    now = datetime.now(timezone.utc)
    data = {
        "schema_version": "1",
        "release_id": "companion-0.2.0",
        "target": "macos-arm64",
        "artifact": "companion-0.2.0.tar.gz",
        "artifact_sha256": hashlib.sha256(artifact).hexdigest(),
        "signature": "companion-0.2.0.sig",
        "min_updater_version": "0.1.0",
        "from_versions": ["0.1.0"],
        "healthcheck": "companion.selftest",
        "created_at": (now - timedelta(minutes=1)).isoformat(),
        "expires_at": (now + timedelta(hours=1)).isoformat(),
    }
    data.update(overrides)
    return canonical_manifest(data)


@skipUnless(find_spec("cryptography"), "optional updater crypto dependency not installed")
class SignedUpdaterTests(unittest.TestCase):
    def setUp(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

        self.private = Ed25519PrivateKey.generate()
        self.public = self.private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        self.artifact = make_archive()
        self.raw = manifest_for(self.artifact)
        self.signature = self.private.sign(self.raw)

    def test_verify_valid_signed_manifest(self):
        data, digest = verify_signed_manifest(
            self.raw, self.signature, self.public,
            platform="macos-arm64", current_version="0.1.0",
        )
        self.assertEqual(data["release_id"], "companion-0.2.0")
        self.assertEqual(len(digest), 64)

    def test_reject_tampered_manifest(self):
        tampered = self.raw.replace(b"0.2.0", b"0.3.0")
        with self.assertRaisesRegex(TaskError, "signature"):
            verify_signed_manifest(tampered, self.signature, self.public,
                                   platform="macos-arm64", current_version="0.1.0")

    def test_reject_wrong_public_key(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        other = Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        with self.assertRaisesRegex(TaskError, "signature"):
            verify_signed_manifest(self.raw, self.signature, other,
                                   platform="macos-arm64", current_version="0.1.0")

    def test_reject_noncanonical_manifest(self):
        raw = self.raw + b"\n"
        signature = self.private.sign(raw)
        with self.assertRaisesRegex(TaskError, "canonical"):
            verify_signed_manifest(raw, signature, self.public,
                                   platform="macos-arm64", current_version="0.1.0")

    def test_reject_downgrade(self):
        raw = manifest_for(self.artifact, release_id="companion-0.1.0")
        with self.assertRaisesRegex(TaskError, "newer"):
            verify_signed_manifest(raw, self.private.sign(raw), self.public,
                                   platform="macos-arm64", current_version="0.1.0")

    def test_stage_signed_archive_without_activation(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = stage_signed_update(
                self.raw, self.signature, self.artifact, self.public,
                Path(tmp) / "versions", platform="macos-arm64", current_version="0.1.0",
            )
            self.assertEqual(result["status"], "staged")
            self.assertFalse(result["activated"])
            self.assertEqual(len(result["signer_key_id"]), 16)
            self.assertTrue((Path(result["staged_path"]) / "worker" / "companion.py").is_file())
            self.assertFalse((Path(tmp) / "versions" / "active").exists())

    def test_reject_tampered_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(TaskError, "artifact digest"):
                stage_signed_update(
                    self.raw, self.signature, self.artifact + b"x", self.public,
                    Path(tmp) / "versions", platform="macos-arm64", current_version="0.1.0",
                )

    def test_reject_archive_path_traversal(self):
        bad = make_archive({"worker/../../escape": b"no"})
        raw = manifest_for(bad)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(TaskError, "traversal"):
                stage_signed_update(raw, self.private.sign(raw), bad, self.public,
                                    Path(tmp) / "versions", platform="macos-arm64", current_version="0.1.0")

    def test_reject_archive_symlink(self):
        bad = make_archive({"worker/link": tarfile.SYMTYPE})
        raw = manifest_for(bad)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(TaskError, "links"):
                stage_signed_update(raw, self.private.sign(raw), bad, self.public,
                                    Path(tmp) / "versions", platform="macos-arm64", current_version="0.1.0")

    def test_reject_duplicate_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "versions"
            stage_signed_update(self.raw, self.signature, self.artifact, self.public,
                                root, platform="macos-arm64", current_version="0.1.0")
            with self.assertRaisesRegex(TaskError, "already staged"):
                stage_signed_update(self.raw, self.signature, self.artifact, self.public,
                                    root, platform="macos-arm64", current_version="0.1.0")
