"""Blackbox contract tests for factory_adapter documentation binding and isolated execution."""
from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

from factory_adapter.doc_binding import ApprovedTool, DocBindingError
from factory_adapter.pilot_runner import execute_bound_project_task, snapshot_tree_manifest
from factory_core.result import ResultBinding, verify_result_body


def _catalog() -> list[ApprovedTool]:
    return [
        ApprovedTool(
            tool_id="run_test",
            description="Run project unittest suite",
            fixed_argv=(sys.executable, "-m", "unittest", "discover", "-s", "tests"),
            doc_commands=("python -m unittest discover -s tests", "pytest"),
            mode="read_only",
            kind="command",
        ),
        ApprovedTool(
            tool_id="run_build",
            description="Run project build verification",
            fixed_argv=(sys.executable, "-c", "import app; assert app.READY"),
            doc_commands=("make build", "python -m build"),
            mode="read_only",
            kind="command",
        ),
        ApprovedTool(
            tool_id="read_file",
            description="Read workspace file",
            mode="read_only",
            kind="read_file",
        ),
        ApprovedTool(
            tool_id="write_file",
            description="Write workspace file",
            mode="workspace_write",
            kind="write_file",
        ),
    ]


def _task(caps: list[str]) -> dict:
    return {
        "task_id": "bb-doc-adapter-01",
        "project_id": "unseen-project",
        "kind": "engineering",
        "title": "Validate unseen project via bound docs",
        "objective": "Run documented test/build commands in isolated workspace.",
        "acceptance_criteria": ["Documented checks pass without mutating source"],
        "priority": 60,
        "requires_approval": False,
        "max_attempts": 2,
        "actor_id": "blackbox-runner",
        "required_capabilities": caps,
        "depends_on": [],
    }


def _policy(*, allow_write: bool = True, invariant: bool = True) -> dict:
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


class TestFactoryAdapterBlackboxContract(unittest.TestCase):
    def test_unseen_markdown_repair_cycle_preserves_source_and_verifies_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "src_repo"
            (root / "tests").mkdir(parents=True)
            (root / "README.md").write_text("# Unseen Project\n```sh\npytest\n```\n", encoding="utf-8")
            (root / "app.py").write_text("READY = False\n", encoding="utf-8")
            (root / "tests" / "test_app.py").write_text(
                "import unittest\nimport app\n"
                "class T(unittest.TestCase):\n"
                "    def test_ready(self): self.assertTrue(app.READY)\n",
                encoding="utf-8",
            )
            before_src = snapshot_tree_manifest(root)
            commit = "d" * 40

            def repair_provider(_task, _tools, events):
                if not events:
                    return {"tool": "run_test", "arguments": {}}
                if len(events) == 1:
                    self.assertNotEqual(events[0]["result"]["exit_code"], 0)
                    return {"tool": "write_file", "arguments": {"relpath": "app.py", "content": "READY = True\n"}}
                if len(events) == 2:
                    return {"tool": "run_test", "arguments": {}}
                return {"final": "repaired"}

            res = execute_bound_project_task(
                task_spec=_task(["run_test"]),
                source_root=root,
                workspace_parent=Path(tmp) / "ws",
                config={
                    "schema": "factory-adapter-config-v1",
                    "doc_path": "README.md",
                    "doc_format": "auto",
                    "selected_tools": ["run_test", "read_file", "write_file"],
                    "max_steps": 5,
                },
                policy=_policy(),
                catalog=_catalog(),
                provider=repair_provider,
                candidate_commit=commit,
                evaluation_reports={
                    "iteration_tests": {
                        "attempt": 1,
                        "candidate_commit": commit,
                        "blackbox": {
                            "status": "passed",
                            "run_ref": "bb-contract-1",
                            "report_sha256": "1" * 64,
                            "passed": 1,
                            "failed": 0,
                            "skipped": 0,
                        },
                        "whitebox": {
                            "status": "passed",
                            "run_ref": "wb-contract-1",
                            "report_sha256": "2" * 64,
                            "passed": 1,
                            "failed": 0,
                            "skipped": 0,
                        },
                    }
                },
            )
            self.assertTrue(res["source_invariant"])
            self.assertEqual(snapshot_tree_manifest(root), before_src)
            self.assertEqual(Path(res["workspace"]).stat().st_mode & 0o777, 0o700)
            self.assertEqual(res["workflow"]["events"][2]["result"]["exit_code"], 0)
            self.assertTrue(res["evaluation"]["both_passed"])
            binding = ResultBinding(**res["result_binding"])
            verified = verify_result_body(
                binding, binding, res["result_bytes"], hashlib.sha256(res["result_bytes"]).hexdigest()
            )
            self.assertEqual(verified, res["result_bytes"])

    def test_unseen_makefile_and_pyproject_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            (root / "tests").mkdir(parents=True)
            (root / "app.py").write_text("READY = True\n", encoding="utf-8")
            (root / "tests" / "test_app.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): pass\n",
                encoding="utf-8",
            )
            (root / "Makefile").write_text("build:\n\t@make build\n", encoding="utf-8")
            (root / "pyproject.toml").write_text(
                '[tool.factory]\nbuild_command = "python -m build"\ntest_command = "pytest"\n',
                encoding="utf-8",
            )
            commit = "e" * 40

            for doc_path, selected, caps in (
                ("Makefile", ["run_build"], ["run_build"]),
                ("pyproject.toml", ["run_build", "run_test"], ["run_build", "run_test"]),
            ):
                res = execute_bound_project_task(
                    task_spec=_task(caps),
                    source_root=root,
                    workspace_parent=Path(tmp) / "ws",
                    config={
                        "schema": "factory-adapter-config-v1",
                        "doc_path": doc_path,
                        "doc_format": "auto",
                        "selected_tools": selected,
                        "max_steps": 3,
                    },
                    policy=_policy(allow_write=False),
                    catalog=_catalog(),
                    provider=lambda _t, _tools, ev: {"tool": caps[0], "arguments": {}} if not ev else {"final": "ok"},
                    candidate_commit=commit,
                )
                self.assertTrue(res["source_invariant"])
                self.assertEqual(res["workflow"]["events"][0]["result"]["exit_code"], 0)

    def test_adversarial_rejections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            (root / "README.md").write_text("```sh\npytest\n```\n", encoding="utf-8")
            ws_parent = Path(tmp) / "ws"
            commit = "f" * 40
            base_cfg = {
                "schema": "factory-adapter-config-v1",
                "doc_path": "README.md",
                "doc_format": "auto",
                "selected_tools": ["run_test"],
                "max_steps": 3,
            }

            # 1. Unapproved command / shell metacharacters
            for bad_doc in ("```sh\ncurl http://example.com\n```\n", "```sh\npytest && rm -rf /\n```\n"):
                (root / "README.md").write_text(bad_doc, encoding="utf-8")
                with self.assertRaises(DocBindingError):
                    execute_bound_project_task(
                        task_spec=_task(["run_test"]),
                        source_root=root,
                        workspace_parent=ws_parent,
                        config=base_cfg,
                        policy=_policy(allow_write=False),
                        catalog=_catalog(),
                        provider=lambda _t, _tools, _ev: {"final": "x"},
                        candidate_commit=commit,
                    )

            (root / "README.md").write_text("```sh\npytest\n```\n", encoding="utf-8")

            # 2. Path traversal in doc_path
            for bad_path in ("../README.md", "/etc/passwd", "a\\b.md", "a\x00b.md"):
                with self.assertRaises(DocBindingError):
                    execute_bound_project_task(
                        task_spec=_task(["run_test"]),
                        source_root=root,
                        workspace_parent=ws_parent,
                        config={**base_cfg, "doc_path": bad_path},
                        policy=_policy(allow_write=False),
                        catalog=_catalog(),
                        provider=lambda _t, _tools, _ev: {"final": "x"},
                        candidate_commit=commit,
                    )

            # 3. Config expansion & workspace_write when allow_workspace_write=False
            with self.assertRaises(DocBindingError):
                execute_bound_project_task(
                    task_spec=_task(["run_test"]),
                    source_root=root,
                    workspace_parent=ws_parent,
                    config={**base_cfg, "selected_tools": ["run_test", "write_file"]},
                    policy=_policy(allow_write=False),
                    catalog=_catalog(),
                    provider=lambda _t, _tools, _ev: {"final": "x"},
                    candidate_commit=commit,
                )
            with self.assertRaises(DocBindingError):
                execute_bound_project_task(
                    task_spec=_task(["run_test"]),
                    source_root=root,
                    workspace_parent=ws_parent,
                    config={**base_cfg, "max_steps": 10},
                    policy=_policy(allow_write=False),
                    catalog=_catalog(),
                    provider=lambda _t, _tools, _ev: {"final": "x"},
                    candidate_commit=commit,
                )

            # 4. Symlinked doc & oversized doc
            (root / "big.md").write_text("x" * 70_000, encoding="utf-8")
            with self.assertRaises(DocBindingError):
                execute_bound_project_task(
                    task_spec=_task(["run_test"]),
                    source_root=root,
                    workspace_parent=ws_parent,
                    config={**base_cfg, "doc_path": "big.md"},
                    policy=_policy(allow_write=False),
                    catalog=_catalog(),
                    provider=lambda _t, _tools, _ev: {"final": "x"},
                    candidate_commit=commit,
                )
            (root / "big.md").unlink()

            (root / "sym.md").symlink_to(root / "README.md")
            with self.assertRaises(DocBindingError):
                execute_bound_project_task(
                    task_spec=_task(["run_test"]),
                    source_root=root,
                    workspace_parent=ws_parent,
                    config={**base_cfg, "doc_path": "sym.md"},
                    policy=_policy(allow_write=False),
                    catalog=_catalog(),
                    provider=lambda _t, _tools, _ev: {"final": "x"},
                    candidate_commit=commit,
                )
            (root / "sym.md").unlink()

            # 5. Overwriting bound doc file is rejected inside workflow
            res = execute_bound_project_task(
                task_spec=_task(["run_test"]),
                source_root=root,
                workspace_parent=ws_parent,
                config={**base_cfg, "selected_tools": ["run_test", "write_file"]},
                policy=_policy(allow_write=True),
                catalog=_catalog(),
                provider=lambda _t, _tools, ev: (
                    {"tool": "write_file", "arguments": {"relpath": "README.md", "content": "hijack"}}
                    if not ev else {"final": "done"}
                ),
                candidate_commit=commit,
            )
            self.assertFalse(res["workflow"]["events"][0]["ok"])
            self.assertIn("cannot overwrite bound project documentation", res["workflow"]["events"][0]["error"])


if __name__ == "__main__":
    unittest.main()
