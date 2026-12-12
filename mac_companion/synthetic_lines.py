"""Local planning, execution, and read-only acceptance for one approved task shape."""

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


def _spec(raw: bytes) -> dict:
    return {
        "plan": ["read_bound_input", "count_nonempty_utf8_lines", "publish_result"],
        "check": {
            "kind": "count_nonempty_utf8_lines_v1",
            "input": "input.txt",
            "input_sha256": hashlib.sha256(raw).hexdigest(),
            "result": "result.json",
            "encoding": "utf8_json_with_lf",
        },
    }


def _expected(raw: bytes) -> bytes:
    count = sum(bool(line) for line in raw.decode("utf-8").splitlines())
    return (json.dumps({"count": count}, separators=(",", ":")) + "\n").encode("utf-8")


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
            artifact: str = "result.json") -> dict:
    _private_directory(root)
    ledger = root / "tasks.sqlite3"
    if action == "plan":
        if objective != OBJECTIVE:
            raise ValueError("unsupported synthetic objective")
        raw = _read(root / "input.txt")
        _expected(raw)
        payload = _spec(raw)
        task = supervisor.create_task(
            ledger, task_id=task_id, project_id=PROJECT, kind="validation",
            title="Count nonempty lines in a synthetic input", objective=objective,
            acceptance_criteria=["Result matches the exact UTF-8 JSON line count.",
                                 "Input remains byte-identical to the planned input."],
            payload=payload,
        )
        return {"task_id": task_id, "stage": action, "payload_sha256": task["payload_sha256"],
                **payload}

    task = supervisor.get_task(ledger, task_id, include_payload=True, read_only=True)
    if task is None or task["project_id"] != PROJECT or task["objective"] != OBJECTIVE:
        raise ValueError("unknown synthetic line count task")
    specification = task["payload"]
    raw = _read(root / "input.txt")
    if specification != _spec(raw):
        raise ValueError("input or check differs from the persisted task")
    expected = _expected(raw)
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
