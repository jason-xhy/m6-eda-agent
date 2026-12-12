import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import run_iteration_suite as runner


class SuiteRunnerTests(unittest.TestCase):
    def execute(self, fn):
        case = unittest.FunctionTestCase(fn)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            identity = {"candidate_commit": "a" * 40, "run_id": 1,
                        "run_attempt": 1, "job": "blackbox-contract"}
            with patch.object(runner, "_identity", return_value=identity), \
                 patch.object(runner, "_clean_tracked", return_value=True), \
                 patch.object(runner, "_load", return_value=unittest.TestSuite([case])):
                code = runner.run("blackbox", path)
            return code, json.loads(path.read_text())

    def test_whitebox_discovers_orchestrator_and_capability_registry_tests(self):
        def flatten(suite):
            for item in suite:
                if isinstance(item, unittest.TestSuite):
                    yield from flatten(item)
                else:
                    yield item
        identifiers = [test.id() for test in flatten(runner._load("whitebox"))]
        self.assertTrue(any("test_mac_orchestrator_visual_observer" in item for item in identifiers))
        self.assertIn(
            "test_mac_companion_d004_workspace.D004WorkspaceWhiteboxTests.test_real_git_branch_commit_and_input",
            identifiers,
        )
        self.assertIn(
            "test_mac_companion_synthetic_lines.SyntheticLinesWhiteboxTests.test_check_reads_both_artifacts",
            identifiers,
        )
        registry_tests = [name.rsplit(".", 1)[1] for name in identifiers
                          if ".GeneratedCapabilityTrustTests." in name]
        self.assertCountEqual(registry_tests, [
            "test_builtin_name_and_invalid_schema_are_rejected",
            "test_published_snapshot_cannot_change_admitted_bytes_or_grant_permission",
            "test_stale_test_and_wrong_evaluator_cannot_authorize_revised_bytes",
        ])

    def test_counts_actual_success(self):
        code, report = self.execute(lambda: None)
        self.assertEqual(code, 0)
        self.assertEqual((report["status"], report["passed"], report["failed"]),
                         ("passed", 1, 0))

    def test_counts_actual_failure(self):
        def fail():
            raise AssertionError("expected test fixture failure")
        code, report = self.execute(fail)
        self.assertEqual(code, 1)
        self.assertEqual((report["status"], report["passed"], report["failed"]),
                         ("failed", 0, 1))

    def test_all_skipped_is_not_green(self):
        def skip():
            raise unittest.SkipTest("expected test fixture skip")
        code, report = self.execute(skip)
        self.assertEqual(code, 1)
        self.assertEqual((report["status"], report["passed"], report["skipped"]),
                         ("blocked", 0, 1))
