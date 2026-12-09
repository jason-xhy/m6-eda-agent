"""Fail-closed execution policy. v1 permits read-only capabilities only by default."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, FrozenSet

from factory_core.contracts import ApprovalGrant, CapabilitySpec, RiskLevel, TaskSpec


class PolicyDenied(PermissionError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class ExecutionPolicy:
    policy_id: str
    allowed_capabilities: FrozenSet[str]
    allowed_risks: FrozenSet[RiskLevel] = frozenset({RiskLevel.READ_ONLY})
    max_calls_per_task: int = 20
    approval_verifier: Callable[[ApprovalGrant], bool] | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.policy_id, str) or not self.policy_id.strip():
            raise ValueError("policy_id required")
        if not isinstance(self.allowed_capabilities, frozenset) or any(
            not isinstance(x, str) or not x for x in self.allowed_capabilities
        ):
            raise ValueError("allowed_capabilities must be a frozen set")
        if not isinstance(self.allowed_risks, frozenset) or any(
            not isinstance(x, RiskLevel) for x in self.allowed_risks
        ):
            raise ValueError("allowed_risks must be a frozen set of RiskLevel")
        if type(self.max_calls_per_task) is not int or not 1 <= self.max_calls_per_task <= 500:
            raise ValueError("max_calls_per_task must be between 1 and 500")
        if self.approval_verifier is not None and not callable(self.approval_verifier):
            raise ValueError("approval_verifier must be callable")

    def authorize(self, task: TaskSpec, capability: CapabilitySpec, call_count: int,
                  arguments_sha256: str, approval: ApprovalGrant | None = None) -> None:
        if capability.name not in task.allowed_capabilities:
            raise PolicyDenied("TASK_CAPABILITY_NOT_GRANTED")
        if capability.name not in self.allowed_capabilities:
            raise PolicyDenied("POLICY_CAPABILITY_NOT_GRANTED")
        if capability.risk not in self.allowed_risks:
            raise PolicyDenied("RISK_LEVEL_NOT_ALLOWED")
        if capability.risk != RiskLevel.READ_ONLY:
            if approval is None:
                raise PolicyDenied("INDEPENDENT_APPROVAL_REQUIRED")
            if task.builder_id is None or approval.builder_id != task.builder_id:
                raise PolicyDenied("APPROVAL_BUILDER_MISMATCH")
            if (approval.task_id != task.task_id
                    or approval.project_id != task.project.project_id
                    or approval.project_revision != task.project.source_revision
                    or approval.capability != capability.name
                    or approval.arguments_sha256 != arguments_sha256):
                raise PolicyDenied("APPROVAL_BINDING_MISMATCH")
            if len({approval.builder_id, approval.evaluator_id, approval.approver_id}) != 3:
                raise PolicyDenied("APPROVAL_ROLES_NOT_INDEPENDENT")
            now = datetime.now(timezone.utc)
            issued = datetime.fromisoformat(approval.issued_at.replace("Z", "+00:00"))
            expires = datetime.fromisoformat(approval.expires_at.replace("Z", "+00:00"))
            if issued > now or expires <= now:
                raise PolicyDenied("APPROVAL_EXPIRED_OR_NOT_YET_VALID")
            if self.approval_verifier is None:
                raise PolicyDenied("APPROVAL_NOT_AUTHENTICATED")
            try:
                verified = self.approval_verifier(approval)
            except Exception as exc:
                raise PolicyDenied("APPROVAL_VERIFIER_ERROR") from exc
            if verified is not True:
                raise PolicyDenied("APPROVAL_NOT_AUTHENTICATED")
        if capability.project_types and task.project.project_type not in capability.project_types:
            raise PolicyDenied("PROJECT_TYPE_NOT_SUPPORTED")
        if type(call_count) is not int or call_count < 0:
            raise PolicyDenied("INVALID_CALL_COUNT")
        if call_count >= min(task.max_calls, self.max_calls_per_task):
            raise PolicyDenied("CALL_BUDGET_EXHAUSTED")
