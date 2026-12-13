"""Whitebox unit tests and dependency-isolation guard for factory_adapter."""
from __future__ import annotations

import ast
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path

from factory_adapter.doc_binding import (
    ApprovedTool,
    DocBindingError,
    bind_project_toolchain,
    discover_documented_commands,
    read_bounded_regular_file,
    safe_project_path,
    validate_catalog,
    validate_config,
    validate_policy,
)
from factory_adapter.pilot_runner import (
    _atomic_write_utf8,
    _sanitized_env,
    execute_bound_project_task,
    prepare_isolated_workspace,
    snapshot_tree_manifest,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_PREFIXES = (
    "m6eda",
    "mac_companion",
    "mac_orchestrator",
    "d004_contract",
    "f006_export",
)


def _sample_catalog() -> list[ApprovedTool]:
    return [
        ApprovedTool(
            tool_id="run_test",
            description="Run project unit tests",
            fixed_argv=(sys.executable, "-m", "unittest", "discover", "-s", "tests"),
            doc_commands=("python -m unittest discover -s tests", "pytest"),
            mode="read_only",
            kind="command",
        ),
        ApprovedTool(
            tool_id="run_build",
            description="Run project build check",
            fixed_argv=(sys.executable, "-c", "print('built')"),
            doc_commands=("make build", "python -m build"),
            mode="read_only",
            kind="command",
        ),
        ApprovedTool(
            tool_id="read_file",
            description="Read a file inside workspace",
            mode="read_only",
            kind="read_file",
            parameters={
                "type": "object",
                "properties": {"relpath": {"type": "string"}},
                "required": ["relpath"],
                "additionalProperties": False,
            },
        ),
        ApprovedTool(
            tool_id="write_file",
            description="Write a file inside workspace",
            mode="workspace_write",
            kind="write_file",
            parameters={
                "type": "object",
                "properties": {
                    "relpath": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["relpath", "content"],
                "additionalProperties": False,
            },
        ),
    ]


def _sample_policy(*, allow_write: bool = True, invariant: bool = True) -> dict:
    allowed = ["run_test", "run_build", "read_file"]
    if allow_write:
        allowed.append("write_file")
    return {
        "schema": "factory-adapter-policy-v1",
        "allowed_tools": allowed,
        "max_steps": 6,
        "allow_workspace_write": allow_write,
        "require_source_invariance": invariant,
    }


def _sample_config(doc_path: str = "README.md", doc_format: str = "auto") -> dict:
    return {
        "schema": "factory-adapter-config-v1",
        "doc_path": doc_path,
        "doc_format": doc_format,
        "selected_tools": ["run_test", "read_file", "write_file"],
        "max_steps": 4,
    }


def _sample_task(req_caps: list[str] | None = None) -> dict:
    return {
        "task_id": "task-doc-adapter-1",
        "project_id": "proj-doc-adapter",
        "kind": "engineering",
        "title": "Repair failing test in isolated workspace",
        "objective": "Discover documented test command and repair failing module.",
        "acceptance_criteria": ["Unit tests pass in isolated workspace"],
        "priority": 50,
        "requires_approval": False,
        "max_attempts": 2,
        "actor_id": "builder-1",
        "required_capabilities": req_caps if req_caps is not None else ["run_test"],
        "depends_on": [],
    }


class TestDependencyIsolation(unittest.TestCase):
    def test_ast_imports_stdlib_and_factory_core_only(self) -> None:
        adapter_dir = REPO_ROOT / "factory_adapter"
        allowed_roots = set(sys.stdlib_module_names) | {"factory_core", "factory_adapter", "__future__"}
        for py_file in sorted(adapter_dir.glob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertNotIn(top, FORBIDDEN_PREFIXES, f"{py_file} imports {alias.name}")
                        self.assertIn(top, allowed_roots, f"{py_file} imports non-stdlib {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    self.assertNotIn(top, FORBIDDEN_PREFIXES, f"{py_file} imports {node.module}")
                    self.assertIn(top, allowed_roots, f"{py_file} imports non-stdlib {node.module}")


class TestDocBindingWhitebox(unittest.TestCase):
    def test_safe_project_path_and_bounded_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            (root / "sub").mkdir()
            (root / "sub" / "README.md").write_text("hello", encoding="utf-8")
            (root / "bad.bin").write_bytes(b"\xff\xfe")
            (root / "big.md").write_text("x" * 70_000, encoding="utf-8")
            sym_root = Path(tmp) / "sym_root"
            sym_root.symlink_to(root)
            (root / "sym_file.md").symlink_to(root / "sub" / "README.md")
            sym_dir = root / "sym_dir"
            sym_dir.symlink_to(root / "sub")

            resolved = safe_project_path(root, "sub/README.md")
            self.assertEqual(resolved, root / "sub" / "README.md")
            _, raw, text = read_bounded_regular_file(root, "sub/README.md")
            self.assertEqual(text, "hello")
            self.assertEqual(len(raw), 5)

            for bad_root in (sym_root, root / "sub" / "README.md"):
                with self.assertRaises(DocBindingError):
                    safe_project_path(bad_root, "sub/README.md")

            for bad_rel in ("", ".", "..", "../x", "/abs", "a\\b", "a\x00b", "sub/", "a//b", "sym_file.md", "sym_dir/README.md"):
                with self.assertRaises(DocBindingError):
                    safe_project_path(root, bad_rel)

            with self.assertRaises(DocBindingError):
                read_bounded_regular_file(root, "missing.md")
            with self.assertRaises(DocBindingError):
                read_bounded_regular_file(root, "sub")
            with self.assertRaises(DocBindingError):
                read_bounded_regular_file(root, "big.md")
            with self.assertRaises(DocBindingError):
                read_bounded_regular_file(root, "bad.bin")

    def test_catalog_validation_rejects_invalid_entries(self) -> None:
        base = _sample_catalog()
        tools, index = validate_catalog(base)
        self.assertIn("run_test", tools)
        self.assertEqual(index["pytest"], "run_test")
        schema = tools["run_test"].schema()
        self.assertEqual(schema["name"], "run_test")
        self.assertEqual(schema["parameters"]["additionalProperties"], False)

        bad_cases = [
            [],
            ["not-a-tool"],
            [ApprovedTool(tool_id="BAD", description="d", fixed_argv=("x",), doc_commands=("x",))],
            [ApprovedTool(tool_id="ok_id", description="   ", fixed_argv=("x",), doc_commands=("x",))],
            [ApprovedTool(tool_id="ok_id", description="d", mode="bad", fixed_argv=("x",), doc_commands=("x",))],
            [ApprovedTool(tool_id="ok_id", description="d", kind="bad", fixed_argv=("x",), doc_commands=("x",))],
            [base[0], base[0]],
            [ApprovedTool(tool_id="ok_id", description="d", fixed_argv=(), doc_commands=("x",))],
            [ApprovedTool(tool_id="ok_id", description="d", fixed_argv=("x",), doc_commands=())],
            [ApprovedTool(tool_id="ok_id", description="d", fixed_argv=("x",), doc_commands=("a | b",))],
            [ApprovedTool(tool_id="ok_id", description="d", fixed_argv=("x",), doc_commands=("'unclosed",))],
            [ApprovedTool(tool_id="ok_id", description="d", fixed_argv=("x",), doc_commands=("   ",))],
            [
                ApprovedTool(tool_id="t1", description="d", fixed_argv=("x",), doc_commands=("pytest",)),
                ApprovedTool(tool_id="t2", description="d", fixed_argv=("y",), doc_commands=("pytest",)),
            ],
            [ApprovedTool(tool_id="r1", description="d", kind="read_file", mode="read_only", fixed_argv=("x",))],
            [ApprovedTool(tool_id="r1", description="d", kind="read_file", mode="workspace_write")],
            [ApprovedTool(tool_id="w1", description="d", kind="write_file", mode="read_only")],
        ]
        for case in bad_cases:
            with self.assertRaises(DocBindingError):
                validate_catalog(case)

    def test_policy_and_config_validation(self) -> None:
        tools, _ = validate_catalog(_sample_catalog())
        pol = _sample_policy()
        clean_pol = validate_policy(pol, tools)
        self.assertEqual(clean_pol["max_steps"], 6)

        bad_policies = [
            "not-dict",
            {"schema": "factory-adapter-policy-v1"},
            {**pol, "schema": "v0"},
            {**pol, "allowed_tools": []},
            {**pol, "allowed_tools": ["unknown"]},
            {**pol, "allowed_tools": ["run_test", "run_test"]},
            {**pol, "max_steps": 0},
            {**pol, "max_steps": 21},
            {**pol, "max_steps": True},
            {**pol, "allow_workspace_write": 1},
            {**pol, "require_source_invariance": "yes"},
            {**pol, "allow_workspace_write": False},
        ]
        for bad in bad_policies:
            with self.assertRaises(DocBindingError):
                validate_policy(bad, tools)

        cfg = _sample_config()
        clean_cfg = validate_config(cfg, clean_pol, tools)
        self.assertEqual(clean_cfg["max_steps"], 4)

        bad_configs = [
            "not-dict",
            {"schema": "factory-adapter-config-v1"},
            {**cfg, "schema": "v0"},
            {**cfg, "doc_path": ""},
            {**cfg, "doc_format": "rst"},
            {**cfg, "selected_tools": []},
            {**cfg, "selected_tools": ["run_test", "run_test"]},
            {**cfg, "selected_tools": ["nonexistent"]},
            {**cfg, "max_steps": 7},
            {**cfg, "max_steps": True},
        ]
        for bad in bad_configs:
            with self.assertRaises(DocBindingError):
                validate_config(bad, clean_pol, tools)

        pol_no_build = {**pol, "allowed_tools": ["run_test", "read_file"]}
        with self.assertRaises(DocBindingError):
            validate_config({**cfg, "selected_tools": ["run_build"]}, pol_no_build, tools)

    def test_discovery_formats_and_binding_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            (root / "README.md").write_text(
                "# Guide\n```sh\n# comment\npytest\n```\n```python\nignored()\n```\n"
                "Run `make build` or `not_a_cmd`.\n测试入口：python -m build。\n",
                encoding="utf-8",
            )
            fmt, digest, cmds = discover_documented_commands(root, "README.md")
            self.assertEqual(fmt, "markdown")
            self.assertEqual(len(digest), 64)
            self.assertEqual(cmds, ("pytest", "make build", "python -m build"))

            (root / "Makefile").write_text(
                "# comment\ntest:\n\t@python -m unittest discover -s tests\n\nvar = 1\n",
                encoding="utf-8",
            )
            fmt_mk, _, cmds_mk = discover_documented_commands(root, "Makefile")
            self.assertEqual(fmt_mk, "makefile")
            self.assertEqual(cmds_mk, ("python -m unittest discover -s tests",))

            (root / "pyproject.toml").write_text(
                '[tool.factory]\nbuild_command = "make build"\ntest_command = "pytest"\n',
                encoding="utf-8",
            )
            fmt_py, _, cmds_py = discover_documented_commands(root, "pyproject.toml")
            self.assertEqual(fmt_py, "pyproject")
            self.assertEqual(cmds_py, ("make build", "pytest"))

            (root / "empty.md").write_text("Nothing here\n", encoding="utf-8")
            (root / "bad.toml").write_text("[tool.factory\n", encoding="utf-8")
            (root / "bad_val.toml").write_text("[tool.factory]\ntest_command = 123\n", encoding="utf-8")
            (root / "no_tool.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
            (root / "notes.txt").write_text("pytest\n", encoding="utf-8")
            (root / "unapproved.md").write_text("```sh\nrm -rf /\n```\n", encoding="utf-8")

            with self.assertRaises(DocBindingError):
                discover_documented_commands(root, "notes.txt")
            with self.assertRaises(DocBindingError):
                discover_documented_commands(root, "bad.toml", doc_format="pyproject")
            with self.assertRaises(DocBindingError):
                discover_documented_commands(root, "bad_val.toml", doc_format="pyproject")
            _, _, empty_toml = discover_documented_commands(root, "no_tool.toml", doc_format="pyproject")
            self.assertEqual(empty_toml, ())

            catalog = _sample_catalog()
            pol = _sample_policy()
            with self.assertRaises(DocBindingError):
                bind_project_toolchain(root, config=_sample_config("empty.md"), policy=pol, catalog=catalog)
            with self.assertRaises(DocBindingError):
                bind_project_toolchain(root, config=_sample_config("unapproved.md"), policy=pol, catalog=catalog)
            with self.assertRaises(DocBindingError):
                bind_project_toolchain(
                    root,
                    config={**_sample_config("Makefile"), "selected_tools": ["run_build"]},
                    policy=pol,
                    catalog=catalog,
                )


class TestPilotRunnerWhitebox(unittest.TestCase):
    def test_snapshot_workspace_atomic_write_and_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src"
            root.mkdir()
            (root / "__pycache__").mkdir()
            (root / "__pycache__" / "a.pyc").write_bytes(b"0")
            (root / ".DS_Store").write_bytes(b"0")
            script = root / "run.sh"
            script.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
            script.chmod(0o755)

            manifest = snapshot_tree_manifest(root)
            self.assertEqual(list(manifest.keys()), ["run.sh"])

            ws_parent = Path(tmp) / "ws_parent"
            ws, before = prepare_isolated_workspace(root, ws_parent)
            self.assertEqual(before, manifest)
            self.assertEqual(ws.stat().st_mode & 0o777, 0o700)
            self.assertEqual((ws / "run.sh").stat().st_mode & 0o100, 0o100)

            sym_ws_parent = Path(tmp) / "sym_ws"
            sym_ws_parent.symlink_to(ws_parent)
            with self.assertRaises(DocBindingError):
                prepare_isolated_workspace(root, sym_ws_parent)

            file_ws_parent = Path(tmp) / "file_ws"
            file_ws_parent.write_text("x", encoding="utf-8")
            with self.assertRaises(DocBindingError):
                prepare_isolated_workspace(root, file_ws_parent)

            (root / "sym.txt").symlink_to(script)
            with self.assertRaises(DocBindingError):
                snapshot_tree_manifest(root)
            (root / "sym.txt").unlink()

            (root / "symdir").symlink_to(ws_parent)
            with self.assertRaises(DocBindingError):
                snapshot_tree_manifest(root)
            (root / "symdir").unlink()

            target = ws / "out.txt"
            digest = _atomic_write_utf8(target, "data")
            self.assertEqual(digest, hashlib.sha256(b"data").hexdigest())

            sym_target = ws / "sym_out.txt"
            sym_target.symlink_to(target)
            with self.assertRaises(DocBindingError):
                _atomic_write_utf8(sym_target, "overwrite")

            env = _sanitized_env({"CUSTOM_KEY": "val"})
            self.assertEqual(env["CUSTOM_KEY"], "val")
            with self.assertRaises(DocBindingError):
                _sanitized_env({"BAD": 123})  # type: ignore[dict-item]

    def test_execute_bound_project_task_fault_and_success_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            (root / "tests").mkdir(parents=True)
            (root / "README.md").write_text("```sh\npytest\n```\n", encoding="utf-8")
            (root / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
            (root / "tests" / "test_app.py").write_text(
                "import unittest\nimport app\n"
                "class T(unittest.TestCase):\n"
                "    def test_v(self): self.assertEqual(app.VALUE, 2)\n",
                encoding="utf-8",
            )
            ws_parent = Path(tmp) / "ws"
            commit = "a" * 40

            with self.assertRaises(DocBindingError):
                execute_bound_project_task(
                    task_spec=_sample_task(["run_build"]),
                    source_root=root,
                    workspace_parent=ws_parent,
                    config=_sample_config(),
                    policy=_sample_policy(),
                    catalog=_sample_catalog(),
                    provider=lambda _t, _tools, _ev: {"final": "noop"},
                    candidate_commit=commit,
                )

            steps = iter([
                {"tool": "run_test", "arguments": {"unexpected": 1}},
                {"tool": "read_file", "arguments": {"wrong": "app.py"}},
                {"tool": "write_file", "arguments": {"relpath": "README.md", "content": "x"}},
                {"tool": "write_file", "arguments": {"relpath": "app.py", "content": 123}},
                {"tool": "read_file", "arguments": {"relpath": "app.py"}},
                {"tool": "write_file", "arguments": {"relpath": "app.py", "content": "VALUE = 2\n"}},
                {"tool": "run_test", "arguments": {}},
                {"final": "fixed"},
            ])

            eval_reports = {
                "iteration_tests": {
                    "attempt": 1,
                    "candidate_commit": commit,
                    "blackbox": {
                        "status": "passed",
                        "run_ref": "bb-1",
                        "report_sha256": "b" * 64,
                        "passed": 2,
                        "failed": 0,
                        "skipped": 0,
                    },
                    "whitebox": {
                        "status": "passed",
                        "run_ref": "wb-1",
                        "report_sha256": "c" * 64,
                        "passed": 5,
                        "failed": 0,
                        "skipped": 0,
                    },
                }
            }
            cfg = {**_sample_config(), "max_steps": 10}
            pol = {**_sample_policy(), "max_steps": 10}
            res = execute_bound_project_task(
                task_spec=_sample_task(),
                source_root=root,
                workspace_parent=ws_parent,
                config=cfg,
                policy=pol,
                catalog=_sample_catalog(),
                provider=lambda _t, _tools, _ev: next(steps),
                candidate_commit=commit,
                evaluation_reports=eval_reports,
            )
            self.assertTrue(res["source_invariant"])
            self.assertEqual(res["workflow"]["status"], "finished")
            self.assertFalse(res["workflow"]["events"][0]["ok"])
            self.assertFalse(res["workflow"]["events"][1]["ok"])
            self.assertFalse(res["workflow"]["events"][2]["ok"])
            self.assertFalse(res["workflow"]["events"][3]["ok"])
            self.assertTrue(res["workflow"]["events"][4]["ok"])
            self.assertTrue(res["workflow"]["events"][5]["ok"])
            self.assertEqual(res["workflow"]["events"][6]["result"]["exit_code"], 0)
            self.assertTrue(res["evaluation"]["both_passed"])

            def mutating_provider(_t, _tools, _ev):
                (root / "app.py").write_text("MUTATED = 9\n", encoding="utf-8")
                return {"final": "mutated"}

            with self.assertRaises(DocBindingError):
                execute_bound_project_task(
                    task_spec=_sample_task(),
                    source_root=root,
                    workspace_parent=ws_parent,
                    config=cfg,
                    policy=pol,
                    catalog=_sample_catalog(),
                    provider=mutating_provider,
                    candidate_commit=commit,
                )


if __name__ == "__main__":
    unittest.main()
