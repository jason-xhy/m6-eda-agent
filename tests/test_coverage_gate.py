import contextlib
import io
import unittest
from scripts.check_test_coverage import TARGETS, check


def report(lines=90, branches=80):
    return {"meta": {"branch_coverage": True},
            "files": {p: {"summary": {"covered_lines": lines, "num_statements": 100,
                                      "covered_branches": branches, "num_branches": 100}}
                      for p in TARGETS}}


class CoverageGateTests(unittest.TestCase):
    def test_core_contract_targets_are_required(self):
        for path in ("factory_core/evaluation.py", "factory_core/task.py", "m6eda/named_connectivity.py",
                     "mac_orchestrator/dispatch_once.py"):
            with self.subTest(path=path):
                self.assertIn(path, TARGETS)
                value = report()
                del value["files"][path]
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaisesRegex(ValueError, path):
                    check(value)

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
