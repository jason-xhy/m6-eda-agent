import os
import tempfile
import unittest
from pathlib import Path

from factory_core.adapters.workspace import WorkspaceInventoryCapability
from factory_core.contracts import ExecutionContext, ProjectDescriptor, RiskLevel, TaskSpec
from factory_core.policy import ExecutionPolicy
from factory_core.registry import CapabilityRegistry
from factory_core.runtime import FactoryRuntime


class WorkspaceAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.workspace = Path(self.tmp.name) / "workspace"
        self.project_root = self.workspace / "sample-repo"
        self.project_root.mkdir(parents=True)
        (self.project_root / "README.md").write_text("# Demo\n")
        (self.project_root / "main.py").write_text("print('hello')\n")
        (self.project_root / ".env").write_text("SECRET=not-for-inventory")
        (self.project_root / "credentials.json").write_text('{"token":"secret"}')
        (self.project_root / ".git").mkdir()
        (self.project_root / ".git" / "config").write_text("[core]\n")

        self.project = ProjectDescriptor(
            "software-demo-001", "software", "git:abc123", str(self.project_root)
        )
        self.task = TaskSpec(
            "workspace-task-001", "Inventory a software repository", self.project,
            ("workspace.files.inventory",), ("Return safe file metadata",),
        )
        self.context = ExecutionContext(
            self.task.task_id, self.project, str(self.workspace), "workspace-trace-001"
        )
        self.registry = CapabilityRegistry()
        self.capability = WorkspaceInventoryCapability()
        self.registry.register(self.capability)
        self.runtime = FactoryRuntime(
            self.registry,
            ExecutionPolicy("workspace-read-only", frozenset({"workspace.files.inventory"})),
        )

    def test_inventory_reads_metadata_only_and_excludes_secrets(self):
        result = self.runtime.execute(
            self.task, self.context, "workspace.files.inventory", {}
        )
        self.assertEqual(result.status, "succeeded")
        data = result.data
        paths = {entry["path"] for entry in data["entries"]}
        self.assertEqual(paths, {"README.md", "main.py"})
        self.assertFalse(data["contents_read"])
        self.assertFalse(data["symlinks_followed"])
        self.assertNotIn("SECRET", str(data))

    def test_inventory_is_bounded(self):
        for i in range(10):
            (self.project_root / f"file-{i}.txt").write_text("x")
        result = self.runtime.execute(
            self.task, self.context, "workspace.files.inventory", {"max_entries": 3}
        )
        self.assertEqual(result.data["entry_count"], 3)
        self.assertTrue(result.data["truncated"])

    def test_inventory_skips_symlinks(self):
        target = self.project_root / "main.py"
        link = self.project_root / "linked.py"
        try:
            link.symlink_to(target)
        except OSError:
            self.skipTest("symlinks unavailable")
        result = self.runtime.execute(
            self.task, self.context, "workspace.files.inventory", {}
        )
        paths = {entry["path"] for entry in result.data["entries"]}
        self.assertNotIn("linked.py", paths)

    def test_reject_project_outside_workspace(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        project = ProjectDescriptor("outside-001", "software", root=str(outside))
        task = TaskSpec("outside-task-001", "Inspect outside", project,
                        ("workspace.files.inventory",), ("Reject scope escape",))
        context = ExecutionContext(task.task_id, project, str(self.workspace), "outside-trace-001")
        result = self.runtime.execute(task, context, "workspace.files.inventory", {})
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, "PERMISSIONERROR")

    def test_arguments_reject_arbitrary_paths(self):
        with self.assertRaisesRegex(ValueError, "unknown"):
            self.capability.validate_arguments({"path": "/etc"})
