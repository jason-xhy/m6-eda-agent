"""Immutable, project-agnostic task and evidence contracts."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import IntEnum
from pathlib import Path
from typing import Any, Mapping

_NAME = re.compile(r"^[a-z][a-z0-9]*(?:\.[a-z][a-z0-9_]*)+$")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{2,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class ContractError(ValueError):
    """Invalid Factory Core contract."""


class RiskLevel(IntEnum):
    READ_ONLY = 0
    WORKSPACE_WRITE = 1
    EXTERNAL_WRITE = 2
    PRIVILEGED = 3


def canonical_json(value: Any) -> bytes:
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ContractError("value is not canonical JSON data") from exc


def digest_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class CapabilitySpec:
    name: str
    version: str
    description: str
    risk: RiskLevel = RiskLevel.READ_ONLY
    project_types: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not _NAME.fullmatch(self.name):
            raise ContractError("invalid capability name")
        if not isinstance(self.version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", self.version):
            raise ContractError("invalid capability version")
        if not isinstance(self.description, str) or not self.description.strip() or len(self.description) > 500:
            raise ContractError("invalid capability description")
        if not isinstance(self.risk, RiskLevel):
            raise ContractError("invalid capability risk")
        if (not isinstance(self.project_types, tuple)
                or any(not isinstance(x, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", x)
                       for x in self.project_types)
                or len(set(self.project_types)) != len(self.project_types)):
            raise ContractError("invalid capability project types")


@dataclass(frozen=True)
class ProjectDescriptor:
    project_id: str
    project_type: str
    source_revision: str | None = None
    root: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.project_id, str) or not _ID.fullmatch(self.project_id):
            raise ContractError("invalid project ID")
        if not isinstance(self.project_type, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", self.project_type):
            raise ContractError("invalid project type")
        if self.source_revision is not None and (
            not isinstance(self.source_revision, str) or len(self.source_revision) > 256
        ):
            raise ContractError("invalid source revision")
        if self.root is not None:
            if not isinstance(self.root, str) or not Path(self.root).is_absolute():
                raise ContractError("project root must be an absolute path")


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    objective: str
    project: ProjectDescriptor
    allowed_capabilities: tuple[str, ...]
    acceptance_criteria: tuple[str, ...]
    max_calls: int = 20
    builder_id: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.task_id, str) or not _ID.fullmatch(self.task_id):
            raise ContractError("invalid task ID")
        if not isinstance(self.objective, str) or not self.objective.strip() or len(self.objective) > 8_000:
            raise ContractError("invalid task objective")
        if not isinstance(self.project, ProjectDescriptor):
            raise ContractError("invalid project descriptor")
        if (not isinstance(self.allowed_capabilities, tuple) or not self.allowed_capabilities
                or any(not isinstance(x, str) or not _NAME.fullmatch(x) for x in self.allowed_capabilities)
                or len(set(self.allowed_capabilities)) != len(self.allowed_capabilities)):
            raise ContractError("invalid allowed capability list")
        if (not isinstance(self.acceptance_criteria, tuple) or not self.acceptance_criteria
                or any(not isinstance(x, str) or not x.strip() or len(x) > 1000
                       for x in self.acceptance_criteria)):
            raise ContractError("invalid acceptance criteria")
        if type(self.max_calls) is not int or not 1 <= self.max_calls <= 500:
            raise ContractError("max_calls must be between 1 and 500")
        if self.builder_id is not None and (not isinstance(self.builder_id, str) or not _ID.fullmatch(self.builder_id)):
            raise ContractError("invalid builder ID")


@dataclass(frozen=True)
class ExecutionContext:
    task_id: str
    project: ProjectDescriptor
    workspace_root: str
    trace_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.task_id, str) or not _ID.fullmatch(self.task_id):
            raise ContractError("invalid context task ID")
        if not isinstance(self.project, ProjectDescriptor):
            raise ContractError("invalid context project")
        if not isinstance(self.workspace_root, str) or not Path(self.workspace_root).is_absolute():
            raise ContractError("workspace root must be an absolute path")
        if not isinstance(self.trace_id, str) or not _ID.fullmatch(self.trace_id):
            raise ContractError("invalid trace ID")


@dataclass(frozen=True)
class ExecutionEvidence:
    task_id: str
    capability: str
    capability_version: str
    arguments_sha256: str
    result_sha256: str | None
    started_at: str
    completed_at: str
    status: str

    def __post_init__(self) -> None:
        if not _ID.fullmatch(self.task_id):
            raise ContractError("invalid evidence task ID")
        if not _NAME.fullmatch(self.capability):
            raise ContractError("invalid evidence capability")
        if not re.fullmatch(r"\d+\.\d+\.\d+", self.capability_version):
            raise ContractError("invalid evidence capability version")
        if not _SHA256.fullmatch(self.arguments_sha256):
            raise ContractError("invalid arguments digest")
        if self.result_sha256 is not None and not _SHA256.fullmatch(self.result_sha256):
            raise ContractError("invalid result digest")
        if self.status not in {"succeeded", "failed", "denied"}:
            raise ContractError("invalid evidence status")


@dataclass(frozen=True)
class ExecutionResult:
    status: str
    data: Mapping[str, Any] | None
    evidence: ExecutionEvidence
    error_code: str | None = None

    def __post_init__(self) -> None:
        if self.status not in {"succeeded", "failed", "denied"}:
            raise ContractError("invalid execution result status")
        if self.error_code is not None and (
            not isinstance(self.error_code, str) or not re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", self.error_code)
        ):
            raise ContractError("invalid execution error code")
        if self.data is not None:
            canonical_json(dict(self.data))


@dataclass(frozen=True)
class ApprovalGrant:
    """Single-invocation approval binding; authenticity requires a trusted verifier."""
    approval_id: str
    task_id: str
    project_id: str
    project_revision: str
    capability: str
    arguments_sha256: str
    builder_id: str
    evaluator_id: str
    approver_id: str
    issued_at: str
    expires_at: str

    def __post_init__(self) -> None:
        for field_name in ("approval_id", "task_id", "project_id", "builder_id",
                           "evaluator_id", "approver_id"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not _ID.fullmatch(value):
                raise ContractError(f"invalid approval {field_name}")
        if not isinstance(self.project_revision, str) or not self.project_revision or len(self.project_revision) > 256:
            raise ContractError("invalid approval project revision")
        if not isinstance(self.capability, str) or not _NAME.fullmatch(self.capability):
            raise ContractError("invalid approval capability")
        if not isinstance(self.arguments_sha256, str) or not _SHA256.fullmatch(self.arguments_sha256):
            raise ContractError("invalid approval argument digest")
        if len({self.builder_id, self.evaluator_id, self.approver_id}) != 3:
            raise ContractError("builder, evaluator and approver must be distinct")
        parsed = []
        for value in (self.issued_at, self.expires_at):
            if not isinstance(value, str):
                raise ContractError("approval timestamps must be ISO-8601 strings")
            try:
                stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ContractError("invalid approval timestamp") from exc
            if stamp.tzinfo is None:
                raise ContractError("approval timestamps require timezone")
            parsed.append(stamp)
        if parsed[1] <= parsed[0]:
            raise ContractError("approval expiry must follow issue time")
