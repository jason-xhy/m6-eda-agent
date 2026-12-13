"""Local planning, execution, and read-only acceptance for approved counting tasks."""

import hashlib
import json
import os
import stat
import tempfile
from pathlib import Path

from mac_companion import supervisor


OBJECTIVE = (
    "Count nonempty lines in input.txt; only write this task's result.json "
    "inside its temporary output directory."
)
PROJECT = "factory-synthetic-lines"
LIMIT = 64 * 1024
NONEMPTY = "count_nonempty_utf8_lines"
LF_TERMINATED = "count_lf_terminated_utf8_records"


def _read(path: Path) -> bytes:
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("expected a regular file")
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("synthetic file exceeds the local size bound")
    return raw


def _private_directory(path: Path) -> None:
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("synthetic task directory must be owned and mode 0700")


def _count_action(commission: dict) -> str:
    if set(commission) != {"objective", "acceptance_criteria", "constraints", "resources", "allowed_tools"}:
        raise ValueError("expected objective, acceptance criteria, constraints, resources and allowed tools")
    objective = commission["objective"]
    if not isinstance(objective, str) or not objective.strip() or objective != objective.strip():
        raise ValueError("expected a nonempty commission objective")
    constraints = commission["constraints"]
    if (not isinstance(constraints, dict) or set(constraints) != {"preserve_input"}
            or constraints["preserve_input"] is not True
            or commission["resources"] != {"read": "input.txt", "write": "output/result.json"}
            or commission["allowed_tools"] != ["read_bound_input", "publish_result"]):
        raise ValueError("commission exceeds the local synthetic task scope")
    criteria = commission["acceptance_criteria"]
    if criteria == ["nonempty"]:
        return NONEMPTY
    if criteria == ["lf_terminated"]:
        return LF_TERMINATED
    raise ValueError("unsupported synthetic acceptance criterion")


def _spec(raw: bytes, action: str, commission: dict | None) -> dict:
    specification = {
        "plan": ["read_bound_input", action, "publish_result"],
        "check": {
            "kind": action + "_v1",
            "input": "input.txt",
            "input_sha256": hashlib.sha256(raw).hexdigest(),
            "result": "result.json",
            "encoding": "utf8_json_with_lf",
        },
    }
    if commission is not None:
        specification["commission"] = commission
    return specification


def _expected(raw: bytes, action: str) -> bytes:
    text = raw.decode("utf-8")
    count = text.count("\n") if action == LF_TERMINATED else sum(bool(line) for line in text.splitlines())
    return (json.dumps({"count": count}, separators=(",", ":")) + "\n").encode("utf-8")


def expected_result(raw: bytes, action: str) -> bytes:
    """Compute the deterministic expected JSON result bytes for a synthetic line-count action."""
    if action not in (NONEMPTY, LF_TERMINATED):
        raise ValueError("unsupported synthetic line-count action")
    return _expected(raw, action)


def _artifact_name(name: str) -> str:
    if name in ("", ".", "..") or Path(name).name != name or not name.endswith(".json"):
        raise ValueError("artifact must be a JSON basename in the task output directory")
    return name


def _publish(target: Path, content: bytes) -> None:
    descriptor, temp = tempfile.mkstemp(dir=target.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp, target, follow_symlinks=False)
        except FileExistsError:
            if _read(target) != content:
                raise ValueError("a different result already exists")
    finally:
        os.unlink(temp)


def operate(action: str, root: Path, task_id: str, *, objective: str | None = None,
            artifact: str = "result.json", commission: dict | None = None) -> dict:
    _private_directory(root)
    ledger = root / "tasks.sqlite3"
    if action == "plan":
        count_action = NONEMPTY
        title = "Count nonempty lines in a synthetic input"
        if commission is None:
            if objective != OBJECTIVE:
                raise ValueError("unsupported synthetic objective")
            criteria = ["Result matches the exact UTF-8 JSON line count.",
                        "Input remains byte-identical to the planned input."]
            constraints = None
        else:
            if objective is not None:
                raise ValueError("use either objective or commission")
            count_action = _count_action(commission)
            title = "Count records in a synthetic input"
            objective = commission["objective"]
            criteria = commission["acceptance_criteria"]
            constraints = commission["constraints"]
        raw = _read(root / "input.txt")
        _expected(raw, count_action)
        payload = _spec(raw, count_action, commission)
        task = supervisor.create_task(
            ledger, task_id=task_id, project_id=PROJECT, kind="validation",
            title=title, objective=objective,
            acceptance_criteria=criteria, constraints=constraints, payload=payload,
            exclusive_project_task=True,
        )
        return {"task_id": task_id, "stage": action, "payload_sha256": task["payload_sha256"],
                **payload}

    task = supervisor.get_task(ledger, task_id, include_payload=True, read_only=True,
                               exclusive_project_task=True)
    if task is None or task["project_id"] != PROJECT:
        raise ValueError("unknown synthetic line count task")
    specification = task["payload"]
    saved = specification.get("commission")
    count_action = NONEMPTY
    if saved is None:
        if task["objective"] != OBJECTIVE:
            raise ValueError("unknown synthetic line count task")
    else:
        if not isinstance(saved, dict):
            raise ValueError("invalid persisted commission")
        count_action = _count_action(saved)
        if (task["objective"] != saved["objective"]
                or task["acceptance_criteria"] != saved["acceptance_criteria"]
                or task["constraints"] != saved["constraints"]):
            raise ValueError("commission differs from the persisted task")
    raw = _read(root / "input.txt")
    if specification != _spec(raw, count_action, saved):
        raise ValueError("input or check differs from the persisted task")
    expected = _expected(raw, count_action)
    output = root / "output"
    result = {"task_id": task_id, "stage": action, "payload_sha256": task["payload_sha256"]}
    if action == "run":
        output.mkdir(mode=0o700, exist_ok=True)
        _private_directory(output)
        _publish(output / specification["check"]["result"], expected)
        return {**result, "result_sha256": hashlib.sha256(expected).hexdigest()}
    if action == "check":
        _private_directory(output)
        actual = _read(output / _artifact_name(artifact))
        return {**result, "artifact": artifact, "result_sha256": hashlib.sha256(actual).hexdigest(),
                "accepted": actual == expected}
    raise ValueError("unknown synthetic task action")
