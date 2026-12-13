"""White-box packaging metadata, dependency isolation, and Core contract tests."""
from __future__ import annotations

import ast
import hashlib
import sys
import tomllib
import unittest
from pathlib import Path

from factory_core.result import ResultBinding, verify_result_body
from factory_core.task import validate_claim, validate_task
from factory_core.workflow import run_workflow

ROOT = Path(__file__).resolve().parents[1]


class FactoryCoreDistributionWhiteboxTests(unittest.TestCase):
    def test_pyproject_packages_only_factory_core_with_zero_dependencies(self):
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(pyproject["build-system"]["build-backend"], "setuptools.build_meta")
        project = pyproject["project"]
        self.assertEqual(project["name"], "factory-core")
        self.assertEqual(project["dependencies"], [])
        self.assertIn("3.11", project["requires-python"])
        setuptools_cfg = pyproject["tool"]["setuptools"]
        self.assertFalse(setuptools_cfg["include-package-data"])
        include = setuptools_cfg["packages"]["find"]["include"]
        self.assertTrue(all(item == "factory_core" or item.startswith("factory_core.") for item in include))

    def test_factory_core_ast_uses_only_stdlib_and_zero_upward_imports(self):
        core_dir = ROOT / "factory_core"
        files = sorted(path.name for path in core_dir.glob("*.py"))
        self.assertEqual(files, [
            "__init__.py",
            "architecture.py",
            "attestation.py",
            "evaluation.py",
            "result.py",
            "semantic.py",
            "task.py",
            "typed_plan.py",
            "workflow.py",
        ])
        forbidden = {"m6eda", "mac_companion", "mac_orchestrator", "d004_contract", "f006_export",
                     "scripts", "tests"}
        for path in core_dir.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".", 1)[0]
                        self.assertNotIn(top, forbidden, f"{path.name} imports {alias.name}")
                        self.assertIn(top, sys.stdlib_module_names, f"{path.name} imports non-stdlib {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    if node.level == 0 and node.module is not None:
                        top = node.module.split(".", 1)[0]
                        self.assertNotIn(top, forbidden, f"{path.name} imports {node.module}")
                        if top != "factory_core":
                            self.assertIn(top, sys.stdlib_module_names,
                                          f"{path.name} imports non-stdlib {node.module}")

    def test_task_validation_rejects_boundary_and_format_violations(self):
        base = dict(
            task_id="CORE-TASK-001", project_id="proj-a", kind="engineering",
            title="Valid task", objective="Do work", acceptance_criteria=["Done"],
            priority=10, requires_approval=False, max_attempts=2,
            actor_id="builder-1", required_capabilities=["read_doc"], depends_on=["OTHER-001"],
        )
        caps, deps = validate_task(**base)
        self.assertEqual((caps, deps), (["read_doc"], ["OTHER-001"]))
        self.assertEqual(validate_task(**{**base, "required_capabilities": None, "depends_on": None}),
                         ([], []))
        invalid = [
            ("task_id", "x", "invalid task_id"),
            ("project_id", "a", "invalid project_id"),
            ("kind", "unknown", "unsupported task kind"),
            ("title", "   ", "invalid title"),
            ("objective", "", "invalid objective"),
            ("acceptance_criteria", [], "invalid acceptance criteria"),
            ("priority", True, "priority must be an integer"),
            ("requires_approval", "no", "requires_approval must be boolean"),
            ("max_attempts", 0, "max_attempts out of range"),
            ("actor_id", "?", "invalid actor_id"),
            ("required_capabilities", "read_doc", "invalid required_capabilities"),
            ("required_capabilities", ["BAD CAP"], "invalid capability identifier"),
            ("required_capabilities", ["dup", "dup"], "duplicate capability"),
            ("depends_on", "OTHER-001", "invalid dependencies"),
            ("depends_on", ["CORE-TASK-001"], "invalid dependency task_id"),
            ("depends_on", ["DEP-001", "DEP-001"], "duplicate dependency"),
        ]
        for key, value, pattern in invalid:
            with self.subTest(key=key, value=value):
                with self.assertRaisesRegex(ValueError, pattern):
                    validate_task(**{**base, key: value})

    def test_claim_validation_and_result_binding_reject_mismatches(self):
        self.assertTrue(validate_claim(
            target_task_id="CORE-TASK-001", expected_payload_sha256="a" * 64,
            expected_attempt_count=0, builder_id="b-1", workspace_id="ws-1", lease_seconds=60,
        ))
        self.assertFalse(validate_claim(
            target_task_id=None, expected_payload_sha256=None,
            expected_attempt_count=None, builder_id="b-1", workspace_id="ws-1", lease_seconds=60,
        ))
        claim_base = dict(
            target_task_id="CORE-TASK-001", expected_payload_sha256="a" * 64,
            expected_attempt_count=0, builder_id="b-1", workspace_id="ws-1", lease_seconds=60,
        )
        for overrides, pattern in [
            ({"target_task_id": "x"}, "invalid targeted claim"),
            ({"expected_payload_sha256": "bad"}, "invalid targeted claim"),
            ({"expected_attempt_count": True}, "invalid targeted claim"),
            ({"target_task_id": None}, "targeted claim requires task identity"),
            ({"builder_id": "?"}, "invalid builder or workspace identifier"),
            ({"lease_seconds": 10}, "lease_seconds out of range"),
        ]:
            with self.subTest(overrides=overrides):
                with self.assertRaisesRegex(ValueError, pattern):
                    validate_claim(**{**claim_base, **overrides})

        body = b'{"ok":true}'
        expected = ResultBinding("proj-a", "CORE-TASK-001", 1, "a" * 40)
        digest = hashlib.sha256(body).hexdigest()
        self.assertEqual(verify_result_body(expected, expected, body, digest), body)
        with self.assertRaisesRegex(ValueError, "different attempt"):
            verify_result_body(expected, expected._replace(attempt=2), body, digest)
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            verify_result_body(expected, expected, body + b" ", digest)

    def test_workflow_rejects_malformed_provider_actions_and_records_tool_errors(self):
        with self.assertRaisesRegex(ValueError, "invalid provider response"):
            run_workflow(
                {"task_id": "T-1"}, lambda *_: "bad",
                capabilities=[], allowed_tools=[], max_steps=1,
                invoke=lambda *_: None, base_sha256="a" * 64, policy_sha256="b" * 64,
            )
        with self.assertRaisesRegex(ValueError, "invalid action"):
            run_workflow(
                {"task_id": "T-1"}, lambda *_: {"tool": "x"},
                capabilities=[], allowed_tools=[], max_steps=1,
                invoke=lambda *_: None, base_sha256="a" * 64, policy_sha256="b" * 64,
            )

        def fail_invoke(_name, _args):
            raise KeyError("missing key")

        res = run_workflow(
            {"task_id": "T-1"},
            lambda _t, _tools, events: {"final": "done"} if events else {"tool": "ok_tool", "arguments": {}},
            capabilities=[{"name": "ok_tool"}], allowed_tools=["ok_tool"], max_steps=2,
            invoke=fail_invoke, base_sha256="a" * 64, policy_sha256="b" * 64,
        )
        self.assertEqual(res["status"], "finished")
        self.assertFalse(res["events"][0]["ok"])
        self.assertIn("missing key", res["events"][0]["error"])

        ok_res = run_workflow(
            {"task_id": "T-2"},
            lambda _t, _tools, events: {"tool": "denied_tool", "arguments": {}} if events else {"tool": "ok_tool", "arguments": {"x": 1}},
            capabilities=[{"name": "ok_tool"}, {"name": "denied_tool"}], allowed_tools=["ok_tool"], max_steps=2,
            invoke=lambda name, args: {"name": name, "args": args}, base_sha256="a" * 64, policy_sha256="b" * 64,
        )
        self.assertEqual(ok_res["status"], "step_limit")
        self.assertTrue(ok_res["events"][0]["ok"])
        self.assertEqual(ok_res["events"][1]["error"], "tool denied by policy")
