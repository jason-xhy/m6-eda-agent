import contextlib
import io
import unittest
from unittest.mock import patch

from scripts import check_test_coverage
from scripts.check_test_coverage import REQUIRED_TARGETS, TARGETS, check


def report(lines=90, branches=80):
    return {"meta": {"branch_coverage": True},
            "files": {p: {"summary": {"covered_lines": lines, "num_statements": 100,
                                      "covered_branches": branches, "num_branches": 100}}
                      for p in TARGETS}}


class CoverageGateTests(unittest.TestCase):
    def test_configuration_cannot_drop_any_approved_target(self):
        self.assertEqual(len(REQUIRED_TARGETS), 19)
        full_report = report()
        for missing in sorted(REQUIRED_TARGETS):
            reduced = tuple(path for path in TARGETS if path != missing)
            with self.subTest(missing=missing), patch.object(check_test_coverage, "TARGETS", reduced):
                with self.assertRaisesRegex(ValueError, f"missing required coverage configuration: {missing}"):
                    check(full_report)

    def test_report_needs_valid_counts_for_each_approved_target(self):
        for path in sorted(REQUIRED_TARGETS):
            with self.subTest(path=path), contextlib.redirect_stdout(io.StringIO()):
                evidence = report()
                del evidence["files"][path]
                with self.assertRaisesRegex(ValueError, "missing or ambiguous coverage target"):
                    check(evidence)
                for covered, denominator in (("covered_lines", "num_statements"),
                                             ("covered_branches", "num_branches")):
                    evidence = report()
                    evidence["files"][path]["summary"].update({covered: 0, denominator: 0})
                    with self.assertRaisesRegex(ValueError, "invalid coverage counts"):
                        check(evidence)

    def test_valid_additional_collection_target_is_accepted(self):
        added = "mac_companion/configured_extension.py"
        evidence = report()
        evidence["files"][added] = evidence["files"][TARGETS[0]]
        with patch.object(check_test_coverage, "TARGETS", (*TARGETS, added)):
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(check(evidence))
                del evidence["files"][added]
                with self.assertRaisesRegex(ValueError, "missing or ambiguous coverage target"):
                    check(evidence)

    def test_core_contract_targets_are_required(self):
        for path in ("factory_core/evaluation.py", "factory_core/task.py", "m6eda/named_connectivity.py",
                     "mac_orchestrator/dispatch_once.py", "m6eda/generated.py"):
            with self.subTest(path=path):
                self.assertIn(path, TARGETS)
                value = report()
                del value["files"][path]
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, path):
                    check(value)

    def test_factory_core_result_and_workflow_are_coverage_targets(self):
        self.assertIn("factory_core/result.py", TARGETS)
        self.assertIn("factory_core/workflow.py", TARGETS)

    def test_visual_observer_is_an_explicit_coverage_target(self):
        self.assertIn("mac_orchestrator/visual_observer.py", TARGETS)

    def test_d004_workspace_requires_module_and_branch_counts(self):
        path = "mac_companion/d004_workspace.py"
        self.assertIn(path, TARGETS)
        with contextlib.redirect_stdout(io.StringIO()):
            value = report()
            del value["files"][path]
            with self.assertRaisesRegex(ValueError, path):
                check(value)
            value = report()
            value["files"][path]["summary"].update(covered_branches=0, num_branches=0)
            with self.assertRaisesRegex(ValueError, path):
                check(value)

    def test_b_runtime_requires_module_and_branch_counts(self):
        path = "mac_orchestrator/b_runtime.py"
        self.assertIn(path, TARGETS)
        with contextlib.redirect_stdout(io.StringIO()):
            value = report()
            del value["files"][path]
            with self.assertRaisesRegex(ValueError, path):
                check(value)
            value = report()
            del value["files"][path]["summary"]["num_branches"]
            with self.assertRaisesRegex(KeyError, "num_branches"):
                check(value)
            value = report()
            value["files"][path]["summary"].update(covered_branches=0, num_branches=0)
            with self.assertRaisesRegex(ValueError, path):
                check(value)

    def test_companion_cli_requires_coverage(self):
        path = "mac_companion/__main__.py"
        self.assertIn(path, TARGETS)
        value = report()
        del value["files"][path]
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, path):
            check(value)

    def test_synthetic_lines_requires_module_and_branch_counts(self):
        path = "mac_companion/synthetic_lines.py"
        self.assertIn(path, TARGETS)
        with contextlib.redirect_stdout(io.StringIO()):
            value = report()
            del value["files"][path]
            with self.assertRaisesRegex(ValueError, path):
                check(value)
            value = report()
            value["files"][path]["summary"].update(covered_branches=0, num_branches=0)
            with self.assertRaisesRegex(ValueError, path):
                check(value)

    def test_staged_update_modules_must_both_be_collected(self):
        for path in ("mac_companion/update_controller.py", "mac_companion/updater.py"):
            with self.subTest(path=path):
                self.assertIn(path, TARGETS)
                value = report()
                del value["files"][path]
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, path):
                    check(value)

    def test_separate_branch_and_statement_floors(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(check(report()))
            self.assertFalse(check(report(lines=100, branches=64)))
            self.assertFalse(check(report(lines=79, branches=100)))

    def test_missing_module_or_branch_data_fails_closed(self):
        value = report()
        del value["files"][TARGETS[0]]
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(ValueError):
            check(value)
        value = report()
        value["meta"]["branch_coverage"] = False
        with self.assertRaises(ValueError):
            check(value)

    def test_aggregate_does_not_hide_low_file_coverage(self):
        value = report(lines=100, branches=100)
        value["files"][TARGETS[0]]["summary"]["covered_branches"] = 44
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(check(value))
