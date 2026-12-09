import unittest

from factory_core.contracts import (
    CapabilitySpec, ExecutionContext, ProjectDescriptor, RiskLevel, TaskSpec,
)
from factory_core.policy import ExecutionPolicy
from factory_core.registry import CapabilityRegistry
from factory_core.runtime import FactoryRuntime


class DemoCapability:
    def __init__(self, name="demo.project.inspect", risk=RiskLevel.READ_ONLY, project_types=("demo",)):
        self.spec = CapabilitySpec(name, "1.0.0", "Read a demo project", risk, project_types)

    def validate_arguments(self, arguments):
        if set(arguments) - {"detail"}:
            raise ValueError("unknown arguments")
        if "detail" in arguments and type(arguments["detail"]) is not bool:
            raise ValueError("detail must be boolean")

    def execute(self, arguments, context):
        return {"project_id": context.project.project_id, "detail": arguments.get("detail", False)}


def task(max_calls=2, allowed=("demo.project.inspect",), project_type="demo"):
    project = ProjectDescriptor("demo-001", project_type, "revision-1")
    spec = TaskSpec("task-001", "Inspect a demo project", project, allowed,
                    ("Return project metadata",), max_calls)
    context = ExecutionContext("task-001", project, "/tmp/factory-workspace", "trace-001")
    return spec, context


class FactoryCoreTests(unittest.TestCase):
    def setUp(self):
        self.registry = CapabilityRegistry()
        self.capability = DemoCapability()
        self.registry.register(self.capability)
        self.policy = ExecutionPolicy("read-only-v1", frozenset({"demo.project.inspect"}))
        self.runtime = FactoryRuntime(self.registry, self.policy)
        self.task, self.context = task()

    def test_read_only_execution_and_evidence(self):
        result = self.runtime.execute(self.task, self.context, "demo.project.inspect", {"detail": True})
        self.assertEqual(result.status, "succeeded")
        self.assertEqual(result.data["project_id"], "demo-001")
        self.assertEqual(result.evidence.status, "succeeded")
        self.assertEqual(len(result.evidence.arguments_sha256), 64)
        self.assertEqual(len(result.evidence.result_sha256), 64)

    def test_task_allowlist_is_required(self):
        spec, context = task(allowed=("demo.other.read",))
        result = self.runtime.execute(spec, context, "demo.project.inspect", {})
        self.assertEqual(result.status, "denied")
        self.assertEqual(result.error_code, "TASK_CAPABILITY_NOT_GRANTED")

    def test_policy_allowlist_is_required(self):
        runtime = FactoryRuntime(self.registry, ExecutionPolicy("empty", frozenset()))
        result = runtime.execute(self.task, self.context, "demo.project.inspect", {})
        self.assertEqual(result.error_code, "POLICY_CAPABILITY_NOT_GRANTED")

    def test_write_risk_denied_by_default(self):
        registry = CapabilityRegistry()
        registry.register(DemoCapability(name="demo.project.modify", risk=RiskLevel.WORKSPACE_WRITE))
        spec, context = task(allowed=("demo.project.modify",))
        runtime = FactoryRuntime(registry, ExecutionPolicy("read-only", frozenset({"demo.project.modify"})))
        result = runtime.execute(spec, context, "demo.project.modify", {})
        self.assertEqual(result.status, "denied")
        self.assertEqual(result.error_code, "RISK_LEVEL_NOT_ALLOWED")

    def test_project_type_scope(self):
        spec, context = task(project_type="eda")
        result = self.runtime.execute(spec, context, "demo.project.inspect", {})
        self.assertEqual(result.error_code, "PROJECT_TYPE_NOT_SUPPORTED")

    def test_call_budget(self):
        self.runtime.execute(self.task, self.context, "demo.project.inspect", {})
        self.runtime.execute(self.task, self.context, "demo.project.inspect", {})
        result = self.runtime.execute(self.task, self.context, "demo.project.inspect", {})
        self.assertEqual(result.error_code, "CALL_BUDGET_EXHAUSTED")

    def test_duplicate_registration_rejected(self):
        with self.assertRaisesRegex(ValueError, "already registered"):
            self.registry.register(self.capability)

    def test_exception_text_is_not_leaked(self):
        class Broken(DemoCapability):
            def execute(self, arguments, context):
                raise RuntimeError("private path /Users/alice/project and token=secret")
        registry = CapabilityRegistry()
        registry.register(Broken())
        runtime = FactoryRuntime(registry, self.policy)
        result = runtime.execute(self.task, self.context, "demo.project.inspect", {})
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.error_code, "RUNTIMEERROR")
        self.assertNotIn("secret", str(result))
        self.assertNotIn("/Users/alice", str(result))

    def test_context_must_match_task(self):
        wrong = ExecutionContext("task-other", self.context.project, "/tmp/factory-workspace", "trace-001")
        with self.assertRaisesRegex(ValueError, "does not match"):
            self.runtime.execute(self.task, wrong, "demo.project.inspect", {})

    def test_arguments_must_be_canonical_json(self):
        with self.assertRaises(ValueError):
            self.runtime.execute(self.task, self.context, "demo.project.inspect", {"bad": object()})

    def test_task_rejects_duplicate_capabilities(self):
        with self.assertRaises(ValueError):
            TaskSpec("task-002", "Inspect", self.task.project,
                     ("demo.project.inspect", "demo.project.inspect"), ("criteria",))

    def test_project_root_must_be_absolute(self):
        with self.assertRaises(ValueError):
            ProjectDescriptor("demo-001", "demo", root="relative/path")
