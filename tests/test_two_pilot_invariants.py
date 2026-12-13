"""Whitebox invariants for Row 197 two-pilot cross-domain acceptance."""
from __future__ import annotations

import ast
import hashlib
import tomllib
import unittest
from pathlib import Path

from scripts.check_test_coverage import REQUIRED_TARGETS, TARGETS
from scripts.run_iteration_suite import _load

ROOT = Path(__file__).resolve().parents[1]

FROZEN_CORE_SHA256 = {
    "__init__.py": "94206042fbfdea9064ad2136b39c1d2c47088ad00c0d855327789579ec4518a3",
    "architecture.py": "cbcf2d01a4d46911aeec7d9158f3a30514558b6992f364415581912935bcd713",
    "attestation.py": "2539fff18af53422a840a9c6713dee2d618833bf7805540252f1b8fb1dd279be",
    "evaluation.py": "3f0082992a7e964feb6ec315d791b6d205a49fac02df585ce65ea2dae557032f",
    "result.py": "872f26a23f4ac125102885b4d75b582d40fc3daed4ba996f3be744034b8ba1c1",
    "semantic.py": "8cce73b8d6331ce74e0edf31e9495cc01020ac71f95ac6c49a4ed56e4e56ceaa",
    "task.py": "265ebd176ea2a791d0083a377783809e6b680d27b9df6d80f564bd068fbc0128",
    "typed_plan.py": "33fa6877ae8179054dff00e8d57f2886fbafc5ac2725644202ccff5f70c76f61",
    "workflow.py": "da4090f73db6cda3124fe624e62c4d88704783821cc8400f535fbc24f6cb3356",
}


class TwoPilotInvariantsWhiteboxTests(unittest.TestCase):
    def test_frozen_factory_core_sha256_baseline(self) -> None:
        core_dir = ROOT / "factory_core"
        actual = {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(core_dir.glob("*.py"))
        }
        self.assertEqual(actual, FROZEN_CORE_SHA256)

    def test_factory_core_has_no_domain_or_adapter_imports(self) -> None:
        core_dir = ROOT / "factory_core"
        forbidden = {
            "m6eda",
            "factory_adapter",
            "mac_companion",
            "mac_orchestrator",
            "d004_contract",
            "f006_export",
            "scripts",
            "tests",
        }
        for path in sorted(core_dir.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".", 1)[0]
                        self.assertNotIn(top, forbidden)
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    top = node.module.split(".", 1)[0]
                    self.assertNotIn(top, forbidden)

    def test_pyproject_zero_dependencies_and_coverage_targets(self) -> None:
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(pyproject["project"]["dependencies"], [])
        self.assertEqual(len(TARGETS), 38)
        self.assertEqual(len(REQUIRED_TARGETS), 19)
        for expected in (
            "factory_core/result.py",
            "factory_core/workflow.py",
            "factory_adapter/doc_binding.py",
            "factory_adapter/pilot_runner.py",
        ):
            self.assertIn(expected, TARGETS)

    def test_whitebox_suite_loads_two_pilot_and_core_adapter_tests(self) -> None:
        suite = _load("whitebox")
        test_names = []

        def _collect(node):
            if isinstance(node, unittest.TestSuite):
                for child in node:
                    _collect(child)
            else:
                test_names.append(node.id())

        _collect(suite)
        joined = "\n".join(test_names)
        self.assertIn("TwoPilotInvariantsWhiteboxTests", joined)
        self.assertIn("FactoryCoreDistributionWhiteboxTests", joined)
        self.assertIn("TestPilotRunnerWhitebox", joined)
