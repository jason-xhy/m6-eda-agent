"""Exercise the verifier as an external CLI using a disposable GitHub fixture."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[2]
REPO = "example/factory"
COMMIT = "a" * 40
PIN = "b" * 40
PREFIX = "repos/" + REPO


class CIEvidenceCLIContractTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        gh = self.home / "gh"
        gh.write_text("#!" + sys.executable + "\n" + '''
import os, sys, json, base64
from pathlib import Path
if sys.argv[1:6] != ["api", "--hostname", "github.com", "--method", "GET"]:
    sys.exit(3)
data = json.loads((Path(os.environ["HOME"]) / "fixture.json").read_text())
value = data[sys.argv[6]]
if isinstance(value, dict) and "binary" in value:
    sys.stdout.buffer.write(base64.b64decode(value["binary"]))
else:
    print(json.dumps(value))
''')
        gh.chmod(0o700)
        self.env = dict(os.environ, HOME=str(self.home),
                        PATH=str(self.home) + os.pathsep + os.environ.get("PATH", ""))
        self.fixture = {
            PREFIX + "/actions/runs/51": {
                "id": 51, "head_sha": COMMIT, "workflow_id": 41,
                "path": ".github/workflows/test.yml", "event": "push",
                "status": "completed", "conclusion": "success", "run_attempt": 1,
                "repository": {"full_name": REPO, "id": 71},
                "head_repository": {"full_name": REPO, "id": 71}},
            PREFIX + "/contents/.github/workflows/test.yml?ref=" + COMMIT:
                {"type": "file", "path": ".github/workflows/test.yml", "sha": PIN},
        }
        jobs, artifacts = [], []
        for number, (suite, name) in enumerate(
                (("blackbox", "blackbox-contract"), ("whitebox", "whitebox-coverage")), 61):
            report = {"schema_version": "1", "suite": suite, "candidate_commit": COMMIT,
                      "run_id": 51, "run_attempt": 1, "job": name, "status": "passed",
                      "passed": 4, "failed": 0, "skipped": 0,
                      "coverage_gate": True if suite == "whitebox" else None}
            stream = io.BytesIO()
            with zipfile.ZipFile(stream, "w") as archive:
                archive.writestr(suite + "-evidence.json", json.dumps(report))
            raw = stream.getvalue()
            jobs.append({"id": number, "name": name, "head_sha": COMMIT, "run_id": 51,
                         "run_attempt": 1, "status": "completed", "conclusion": "success"})
            artifacts.append({"id": number + 100, "name": "iteration-" + suite + "-1",
                              "expired": False, "size_in_bytes": len(raw),
                              "digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
                              "workflow_run": {"id": 51, "head_sha": COMMIT,
                                               "repository_id": 71, "head_repository_id": 71}})
            self.fixture[PREFIX + f"/actions/artifacts/{number+100}/zip"] = {
                "binary": base64.b64encode(raw).decode()}
        self.fixture[PREFIX + "/actions/runs/51/attempts/1/jobs?per_page=100"] = {
            "total_count": 2, "jobs": jobs}
        self.fixture[PREFIX + "/actions/runs/51/artifacts?per_page=100"] = {
            "total_count": 2, "artifacts": artifacts}

    def cli(self, pin=PIN):
        (self.home / "fixture.json").write_text(json.dumps(self.fixture))
        return subprocess.run(
            [sys.executable, "-m", "mac_companion.ci_evidence",
             "--repository", REPO, "--workflow-id", "41", "--trusted-workflow-blob", pin,
             "--commit", COMMIT, "--run-id", "51", "--task-attempt", "2"],
            cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=15)

    def test_valid_reports_become_distinct_revision_bound_receipts(self):
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        evidence = json.loads(result.stdout)["iteration_tests"]
        self.assertEqual(evidence["attempt"], 2)
        self.assertEqual(evidence["candidate_commit"], COMMIT)
        self.assertEqual(evidence["blackbox"]["passed"], 4)
        self.assertEqual(evidence["whitebox"]["passed"], 4)
        self.assertNotEqual(evidence["blackbox"]["run_ref"], evidence["whitebox"]["run_ref"])

    def test_wrong_trust_pin_or_corrupt_archive_is_blocked(self):
        result = self.cli(pin="c" * 40)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["status"], "blocked")
        self.fixture[PREFIX + "/actions/artifacts/162/zip"]["binary"] = base64.b64encode(b"wrong").decode()
        result = self.cli()
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("iteration_tests", json.loads(result.stdout))
