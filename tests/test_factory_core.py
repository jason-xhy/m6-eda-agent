import unittest

from factory_core.contracts import (
    ApprovalGrant, CapabilitySpec, ExecutionContext, ProjectDescriptor, RiskLevel, TaskSpec, digest_json,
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

    def test_write_capability_requires_independent_approval(self):
        name = "demo.project.modify"
        registry = CapabilityRegistry()
        registry.register(DemoCapability(name=name, risk=RiskLevel.WORKSPACE_WRITE))
        project = ProjectDescriptor("demo-write-001", "demo", "revision-9")
        task = TaskSpec("task-write-001", "Modify a demo project", project,
                        (name,), ("Verify approved modification",), builder_id="builder-1")
        context = ExecutionContext(task.task_id, project, "/tmp/factory-workspace", "trace-write-001")
        policy = ExecutionPolicy(
            "write-with-approval", frozenset({name}),
            frozenset({RiskLevel.READ_ONLY, RiskLevel.WORKSPACE_WRITE}),
            approval_verifier=lambda grant: True,
        )
        result = FactoryRuntime(registry, policy).execute(task, context, name, {})
        self.assertEqual(result.status, "denied")
        self.assertEqual(result.error_code, "INDEPENDENT_APPROVAL_REQUIRED")

    def test_valid_independent_approval_allows_scoped_write(self):
        name = "demo.project.modify"
        registry = CapabilityRegistry()
        registry.register(DemoCapability(name=name, risk=RiskLevel.WORKSPACE_WRITE))
        project = ProjectDescriptor("demo-write-002", "demo", "revision-9")
        task = TaskSpec("task-write-002", "Modify a demo project", project,
                        (name,), ("Verify approved modification",), builder_id="builder-1")
        context = ExecutionContext(task.task_id, project, "/tmp/factory-workspace", "trace-write-002")
        args = {}
        approval = ApprovalGrant(
            "approval-001", task.task_id, project.project_id, "revision-9", name,
            digest_json(args), "builder-1", "evaluator-1", "approver-1",
            "2026-12-09T00:00:00+00:00", "2027-12-09T00:00:00+00:00",
        )
        policy = ExecutionPolicy(
            "write-with-approval", frozenset({name}),
            frozenset({RiskLevel.READ_ONLY, RiskLevel.WORKSPACE_WRITE}),
            approval_verifier=lambda grant: grant.approval_id == "approval-001",
        )
        result = FactoryRuntime(registry, policy).execute(task, context, name, args, approval)
        self.assertEqual(result.status, "succeeded")

    def test_approval_is_bound_to_exact_arguments(self):
        name = "demo.project.modify"
        registry = CapabilityRegistry()
        registry.register(DemoCapability(name=name, risk=RiskLevel.WORKSPACE_WRITE))
        project = ProjectDescriptor("demo-write-003", "demo", "revision-9")
        task = TaskSpec("task-write-003", "Modify a demo project", project,
                        (name,), ("Verify approved modification",), builder_id="builder-1")
        context = ExecutionContext(task.task_id, project, "/tmp/factory-workspace", "trace-write-003")
        approval = ApprovalGrant(
            "approval-002", task.task_id, project.project_id, "revision-9", name,
            digest_json({"detail": True}), "builder-1", "evaluator-1", "approver-1",
            "2026-12-09T00:00:00+00:00", "2027-12-09T00:00:00+00:00",
        )
        policy = ExecutionPolicy(
            "write-with-approval", frozenset({name}),
            frozenset({RiskLevel.READ_ONLY, RiskLevel.WORKSPACE_WRITE}),
            approval_verifier=lambda grant: True,
        )
        result = FactoryRuntime(registry, policy).execute(task, context, name, {}, approval)
        self.assertEqual(result.status, "denied")
        self.assertEqual(result.error_code, "APPROVAL_BINDING_MISMATCH")

    def test_approval_verifier_is_mandatory_for_write(self):
        name = "demo.project.modify"
        registry = CapabilityRegistry()
        registry.register(DemoCapability(name=name, risk=RiskLevel.WORKSPACE_WRITE))
        project = ProjectDescriptor("demo-write-004", "demo", "revision-9")
        task = TaskSpec("task-write-004", "Modify a demo project", project,
                        (name,), ("Verify approved modification",), builder_id="builder-1")
        context = ExecutionContext(task.task_id, project, "/tmp/factory-workspace", "trace-write-004")
        approval = ApprovalGrant(
            "approval-003", task.task_id, project.project_id, "revision-9", name,
            digest_json({}), "builder-1", "evaluator-1", "approver-1",
            "2026-12-09T00:00:00+00:00", "2027-12-09T00:00:00+00:00",
        )
        policy = ExecutionPolicy(
            "write-without-verifier", frozenset({name}),
            frozenset({RiskLevel.READ_ONLY, RiskLevel.WORKSPACE_WRITE}),
        )
        result = FactoryRuntime(registry, policy).execute(task, context, name, {}, approval)
        self.assertEqual(result.error_code, "APPROVAL_NOT_AUTHENTICATED")

    def test_approval_roles_must_be_independent(self):
        with self.assertRaisesRegex(ValueError, "must be distinct"):
            ApprovalGrant(
                "approval-004", "task-write-005", "project-write-005", "revision-9",
                "demo.project.modify", "a" * 64, "builder-1", "builder-1", "approver-1",
                "2026-12-09T00:00:00+00:00", "2027-12-09T00:00:00+00:00",
            )

    def test_approval_cannot_apply_without_project_revision(self):
        name = "demo.project.modify"
        registry = CapabilityRegistry()
        registry.register(DemoCapability(name=name, risk=RiskLevel.WORKSPACE_WRITE))
        project = ProjectDescriptor("demo-write-006", "demo", None)
        task = TaskSpec("task-write-006", "Modify a demo project", project,
                        (name,), ("Verify approved modification",), builder_id="builder-1")
        context = ExecutionContext(task.task_id, project, "/tmp/factory-workspace", "trace-write-006")
        approval = ApprovalGrant(
            "approval-006", task.task_id, project.project_id, "revision-9", name,
            digest_json({}), "builder-1", "evaluator-1", "approver-1",
            "2026-12-09T00:00:00+00:00", "2027-12-09T00:00:00+00:00",
        )
        policy = ExecutionPolicy(
            "write-with-approval", frozenset({name}),
            frozenset({RiskLevel.READ_ONLY, RiskLevel.WORKSPACE_WRITE}),
            approval_verifier=lambda grant: True,
        )
        result = FactoryRuntime(registry, policy).execute(task, context, name, {}, approval)
        self.assertEqual(result.error_code, "APPROVAL_BINDING_MISMATCH")

    def test_expired_approval_is_denied(self):
        name = "demo.project.modify"
        registry = CapabilityRegistry()
        registry.register(DemoCapability(name=name, risk=RiskLevel.WORKSPACE_WRITE))
        project = ProjectDescriptor("demo-write-007", "demo", "revision-9")
        task = TaskSpec("task-write-007", "Modify a demo project", project,
                        (name,), ("Verify approved modification",), builder_id="builder-1")
        context = ExecutionContext(task.task_id, project, "/tmp/factory-workspace", "trace-write-007")
        approval = ApprovalGrant(
            "approval-007", task.task_id, project.project_id, "revision-9", name,
            digest_json({}), "builder-1", "evaluator-1", "approver-1",
            "2020-01-01T00:00:00+00:00", "2020-01-02T00:00:00+00:00",
        )
        policy = ExecutionPolicy(
            "write-with-approval", frozenset({name}),
            frozenset({RiskLevel.READ_ONLY, RiskLevel.WORKSPACE_WRITE}),
            approval_verifier=lambda grant: True,
        )
        result = FactoryRuntime(registry, policy).execute(task, context, name, {}, approval)
        self.assertEqual(result.error_code, "APPROVAL_EXPIRED_OR_NOT_YET_VALID")

    def test_approval_verifier_exception_fails_closed(self):
        name = "demo.project.modify"
        registry = CapabilityRegistry()
        registry.register(DemoCapability(name=name, risk=RiskLevel.WORKSPACE_WRITE))
        project = ProjectDescriptor("demo-write-008", "demo", "revision-9")
        task = TaskSpec("task-write-008", "Modify a demo project", project,
                        (name,), ("Verify approved modification",), builder_id="builder-1")
        context = ExecutionContext(task.task_id, project, "/tmp/factory-workspace", "trace-write-008")
        approval = ApprovalGrant(
            "approval-008", task.task_id, project.project_id, "revision-9", name,
            digest_json({}), "builder-1", "evaluator-1", "approver-1",
            "2026-12-09T00:00:00+00:00", "2027-12-09T00:00:00+00:00",
        )
        def broken_verifier(_grant):
            raise RuntimeError("sensitive verifier diagnostic")
        policy = ExecutionPolicy(
            "write-with-broken-verifier", frozenset({name}),
            frozenset({RiskLevel.READ_ONLY, RiskLevel.WORKSPACE_WRITE}),
            approval_verifier=broken_verifier,
        )
        result = FactoryRuntime(registry, policy).execute(task, context, name, {}, approval)
        self.assertEqual(result.status, "denied")
        self.assertEqual(result.error_code, "APPROVAL_VERIFIER_ERROR")
        self.assertNotIn("sensitive", str(result))
