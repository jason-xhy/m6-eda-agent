"""Task-owned files for the local synthetic workspace contract."""

import os
import stat
import subprocess
from contextlib import contextmanager
from pathlib import Path


def _basename(value):
    if (not isinstance(value, str) or value in ("", ".", "..")
            or Path(value).name != value or "\\" in value or "\x00" in value):
        raise ValueError("expected a workspace filename")
    return value


def validate(spec):
    if (type(spec) is not dict or set(spec) != {"branch", "read", "remove"}
            or not isinstance(spec["branch"], str) or not spec["branch"]
            or "\x00" in spec["branch"]):
        raise ValueError("invalid local workspace declaration")
    result = {"branch": spec["branch"]}
    for key in ("read", "remove"):
        names = spec[key]
        if type(names) is not list or len(names) > 32:
            raise ValueError("invalid local workspace filename list")
        result[key] = [_basename(name) for name in names]
        if len(set(result[key])) != len(names):
            raise ValueError("duplicate local workspace filename")
    return result


@contextmanager
def _directory(path, *, parent=None):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _task_area(tasks, task_id, area):
    with _directory(tasks.parent / "workspaces") as root:
        with _directory(_basename(task_id), parent=root) as task:
            with _directory(area, parent=task) as directory:
                yield directory


def read(tasks, task_id, workspace, commit, branch, name):
    if branch != workspace["branch"] or _basename(name) not in workspace["read"]:
        raise ValueError("workspace branch or input is outside the task declaration")
    with _task_area(tasks, task_id, "repo") as directory:
        repo = tasks.parent / "workspaces" / task_id / "repo"

        def git(*args):
            return subprocess.check_output(["git", "-C", str(repo), *args],
                                           text=True, stderr=subprocess.DEVNULL).strip()

        try:
            observed_branch = git("symbolic-ref", "--short", "HEAD")
            observed_commit = git("rev-parse", "--verify", "HEAD")
        except subprocess.CalledProcessError as exc:
            raise ValueError("workspace Git identity is unavailable") from exc
        if (observed_branch, observed_commit) != (branch, commit):
            raise ValueError("workspace Git identity differs from the task declaration")
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ValueError("workspace input must be a regular file")
            raw = stream.read(65_537)
        if len(raw) > 65_536:
            raise ValueError("workspace input exceeds the local size bound")
        return raw


def cleanup(tasks, task_id, workspace):
    pending = []
    names = workspace["remove"]
    if not names:
        return {"cleanup": "complete", "pending": []}
    try:
        with _task_area(tasks, task_id, "scratch") as directory:
            for name in names:
                try:
                    mode = os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode
                    if not stat.S_ISREG(mode):
                        pending.append(name)
                        continue
                    os.unlink(name, dir_fd=directory)
                except FileNotFoundError:
                    continue
                except OSError:
                    pending.append(name)
    except OSError:
        pending = list(names)
    return {"cleanup": "retry_required" if pending else "complete", "pending": pending}
