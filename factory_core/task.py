"""Shared task declaration and claim request validation."""
import re

TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{2,127}$")
PROJECT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,79}$")
ACTOR_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:@/-]{1,127}$")
_CAPABILITY = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_TASK_KINDS = {"engineering", "research", "maintenance", "integration", "validation"}


def validate_task(*, task_id, project_id, kind, title, objective, acceptance_criteria,
                  priority, requires_approval, max_attempts, actor_id,
                  required_capabilities, depends_on):
    if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
        raise ValueError("invalid task_id")
    if not isinstance(project_id, str) or not PROJECT_ID.fullmatch(project_id):
        raise ValueError("invalid project_id")
    if not isinstance(kind, str) or kind not in _TASK_KINDS:
        raise ValueError("unsupported task kind")
    if not isinstance(title, str) or not title.strip() or len(title) > 160:
        raise ValueError("invalid title")
    if not isinstance(objective, str) or not objective.strip() or len(objective) > 8_000:
        raise ValueError("invalid objective")
    if (not isinstance(acceptance_criteria, list) or not 1 <= len(acceptance_criteria) <= 30
            or any(not isinstance(x, str) or not x.strip() or len(x) > 1_000 for x in acceptance_criteria)):
        raise ValueError("invalid acceptance criteria")
    if type(priority) is not int or not 0 <= priority <= 100:
        raise ValueError("priority must be an integer from 0 to 100")
    if type(requires_approval) is not bool:
        raise ValueError("requires_approval must be boolean")
    if type(max_attempts) is not int or not 1 <= max_attempts <= 10:
        raise ValueError("max_attempts out of range")
    if not ACTOR_ID.fullmatch(actor_id):
        raise ValueError("invalid actor_id")
    capabilities = [] if required_capabilities is None else required_capabilities
    dependencies = [] if depends_on is None else depends_on
    if not isinstance(capabilities, list) or len(capabilities) > 50:
        raise ValueError("invalid required_capabilities")
    if any(not isinstance(x, str) or not _CAPABILITY.fullmatch(x) for x in capabilities):
        raise ValueError("invalid capability identifier")
    if len(set(capabilities)) != len(capabilities):
        raise ValueError("duplicate capability")
    if not isinstance(dependencies, list) or len(dependencies) > 100:
        raise ValueError("invalid dependencies")
    if any(not isinstance(x, str) or not TASK_ID.fullmatch(x) or x == task_id for x in dependencies):
        raise ValueError("invalid dependency task_id")
    if len(set(dependencies)) != len(dependencies):
        raise ValueError("duplicate dependency")
    return capabilities, dependencies


def validate_claim(*, target_task_id, expected_payload_sha256, expected_attempt_count,
                   builder_id, workspace_id, lease_seconds):
    targeted = target_task_id is not None
    if targeted:
        if (not isinstance(target_task_id, str) or not TASK_ID.fullmatch(target_task_id)
                or not isinstance(expected_payload_sha256, str)
                or not _SHA256.fullmatch(expected_payload_sha256)
                or type(expected_attempt_count) is not int
                or not 0 <= expected_attempt_count <= 10):
            raise ValueError("invalid targeted claim")
    elif expected_payload_sha256 is not None or expected_attempt_count is not None:
        raise ValueError("targeted claim requires task identity")
    if (not isinstance(builder_id, str) or not ACTOR_ID.fullmatch(builder_id)
            or not isinstance(workspace_id, str) or not ACTOR_ID.fullmatch(workspace_id)):
        raise ValueError("invalid builder or workspace identifier")
    if type(lease_seconds) is not int or not 30 <= lease_seconds <= 86_400:
        raise ValueError("lease_seconds out of range")
    return targeted
