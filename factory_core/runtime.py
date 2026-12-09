"""Small synchronous execution kernel shared by project-specific applications."""
from __future__ import annotations

from datetime import datetime, timezone
from threading import Lock
from typing import Any, Mapping

from factory_core.contracts import (
    ApprovalGrant, ExecutionContext, ExecutionEvidence, ExecutionResult, TaskSpec, digest_json,
)
from factory_core.policy import ExecutionPolicy, PolicyDenied
from factory_core.registry import CapabilityRegistry


class FactoryRuntime:
    def __init__(self, registry: CapabilityRegistry, policy: ExecutionPolicy):
        self.registry = registry
        self.policy = policy
        self._calls: dict[str, int] = {}
        self._lock = Lock()

    @staticmethod
    def _timestamp() -> str:
        return datetime.now(timezone.utc).isoformat()

    def execute(
        self,
        task: TaskSpec,
        context: ExecutionContext,
        capability_name: str,
        arguments: Mapping[str, Any],
        approval: ApprovalGrant | None = None,
    ) -> ExecutionResult:
        if context.task_id != task.task_id or context.project != task.project:
            raise ValueError("execution context does not match task")
        if not isinstance(arguments, Mapping):
            raise ValueError("capability arguments must be a mapping")
        args = dict(arguments)
        args_digest = digest_json(args)
        try:
            capability = self.registry.resolve(capability_name)
        except KeyError:
            raise
        try:
            with self._lock:
                call_count = self._calls.get(task.task_id, 0)
                self.policy.authorize(task, capability.spec, call_count, args_digest, approval)
                self._calls[task.task_id] = call_count + 1
            capability.validate_arguments(args)
        except PolicyDenied as exc:
            now = self._timestamp()
            evidence = ExecutionEvidence(
                task_id=task.task_id,
                capability=capability_name,
                capability_version=capability.spec.version,
                arguments_sha256=args_digest,
                result_sha256=None,
                started_at=now,
                completed_at=now,
                status="denied",
            )
            return ExecutionResult("denied", None, evidence, exc.code)

        started = self._timestamp()
        try:
            output = capability.execute(args, context)
            if not isinstance(output, Mapping):
                raise TypeError("capability result must be a mapping")
            data = dict(output)
            result_digest = digest_json(data)
            completed = self._timestamp()
            evidence = ExecutionEvidence(
                task_id=task.task_id,
                capability=capability.spec.name,
                capability_version=capability.spec.version,
                arguments_sha256=args_digest,
                result_sha256=result_digest,
                started_at=started,
                completed_at=completed,
                status="succeeded",
            )
            return ExecutionResult("succeeded", data, evidence)
        except Exception as exc:
            completed = self._timestamp()
            evidence = ExecutionEvidence(
                task_id=task.task_id,
                capability=capability.spec.name,
                capability_version=capability.spec.version,
                arguments_sha256=args_digest,
                result_sha256=None,
                started_at=started,
                completed_at=completed,
                status="failed",
            )
            # Exception text can contain secrets or paths; expose only a stable class code.
            code = type(exc).__name__.upper()
            if not code.isascii() or not code.replace("_", "").isalnum():
                code = "CAPABILITY_ERROR"
            return ExecutionResult("failed", None, evidence, code)
