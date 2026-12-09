"""Fail-closed execution policy. v1 permits read-only capabilities only by default."""
from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet

from factory_core.contracts import CapabilitySpec, RiskLevel, TaskSpec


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

    def authorize(self, task: TaskSpec, capability: CapabilitySpec, call_count: int) -> None:
        if capability.name not in task.allowed_capabilities:
            raise PolicyDenied("TASK_CAPABILITY_NOT_GRANTED")
        if capability.name not in self.allowed_capabilities:
            raise PolicyDenied("POLICY_CAPABILITY_NOT_GRANTED")
        if capability.risk not in self.allowed_risks:
            raise PolicyDenied("RISK_LEVEL_NOT_ALLOWED")
        if capability.project_types and task.project.project_type not in capability.project_types:
            raise PolicyDenied("PROJECT_TYPE_NOT_SUPPORTED")
        if type(call_count) is not int or call_count < 0:
            raise PolicyDenied("INVALID_CALL_COUNT")
        if call_count >= min(task.max_calls, self.max_calls_per_task):
            raise PolicyDenied("CALL_BUDGET_EXHAUSTED")
