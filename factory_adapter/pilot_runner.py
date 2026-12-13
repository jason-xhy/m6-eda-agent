"""Isolated workspace execution and Core-bound verification runner."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Sequence

from factory_core.evaluation import both_passed, iteration_reports
from factory_core.result import ResultBinding, verify_result_body
from factory_core.task import validate_task
from factory_core.workflow import run_workflow

from factory_adapter.doc_binding import (
    ApprovedTool,
    DocBindingError,
    bind_project_toolchain,
    read_bounded_regular_file,
    safe_project_path,
)

_IGNORED_PARTS = frozenset({"__pycache__", ".git", ".pytest_cache"})
_SAFE_ENV_KEYS = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR")
_MAX_OUTPUT_CHARS = 16_000


def _sha256_regular_file(path: Path) -> str:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise DocBindingError("expected a regular file in project tree")
        return hashlib.sha256(stream.read()).hexdigest()


def snapshot_tree_manifest(root: Path) -> dict[str, str]:
    """Return sorted ``{relpath: sha256}`` for ``root``; fail closed on symlinks."""
    if not isinstance(root, Path) or root.is_symlink() or not root.is_dir():
        raise DocBindingError("project root must be a real directory")
    manifest: dict[str, str] = {}
    resolved_root = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current_dir = Path(dirpath)
        kept: list[str] = []
        for name in sorted(dirnames):
            if name in _IGNORED_PARTS:
                continue
            candidate = current_dir / name
            if candidate.is_symlink():
                raise DocBindingError("symlinks are forbidden in project tree")
            kept.append(name)
        dirnames[:] = kept
        for name in sorted(filenames):
            if name == ".DS_Store" or name.endswith(".pyc"):
                continue
            candidate = current_dir / name
            if candidate.is_symlink():
                raise DocBindingError("symlinks are forbidden in project tree")
            rel = candidate.resolve().relative_to(resolved_root).as_posix()
            manifest[rel] = _sha256_regular_file(candidate)
    return dict(sorted(manifest.items()))


def prepare_isolated_workspace(
    source_root: Path, workspace_parent: Path
) -> tuple[Path, dict[str, str]]:
    """Copy ``source_root`` into a fresh mode-0700 isolated directory."""
    if not isinstance(workspace_parent, Path) or workspace_parent.is_symlink():
        raise DocBindingError("workspace parent cannot be a symlink")
    if workspace_parent.exists() and not workspace_parent.is_dir():
        raise DocBindingError("workspace parent must be a real directory")
    workspace_parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    before_manifest = snapshot_tree_manifest(source_root)
    workspace = Path(tempfile.mkdtemp(prefix="factory-ws-", dir=workspace_parent))
    workspace.chmod(0o700)
    for relpath in before_manifest:
        src = source_root / relpath
        dst = workspace / relpath
        dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as reader:
            st = os.fstat(reader.fileno())
            if not stat.S_ISREG(st.st_mode):
                raise DocBindingError("expected a regular file in project tree")
            data = reader.read()
        mode = 0o700 if (st.st_mode & 0o100) else 0o600
        out_fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
        with os.fdopen(out_fd, "wb") as writer:
            writer.write(data)
    return workspace, before_manifest


def _atomic_write_utf8(target: Path, content: str) -> str:
    if os.path.islink(target):
        raise DocBindingError("cannot overwrite symlink target")
    encoded = content.encode("utf-8")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = target.parent / f".write-{os.getpid()}-{secrets.token_hex(8)}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, 0o600)
        if os.path.islink(target):
            raise DocBindingError("cannot overwrite symlink target")
        os.replace(tmp, target)
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)
    return hashlib.sha256(encoded).hexdigest()


def _sanitized_env(extra_env: dict[str, str] | None = None) -> dict[str, str]:
    env = {key: os.environ[key] for key in _SAFE_ENV_KEYS if key in os.environ}
    if extra_env:
        for key, value in extra_env.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise DocBindingError("invalid extra environment entry")
            env[key] = value
    return env


def execute_bound_project_task(
    *,
    task_spec: dict[str, Any],
    source_root: Path,
    workspace_parent: Path,
    config: dict[str, Any],
    policy: dict[str, Any],
    catalog: Sequence[ApprovedTool],
    provider: Callable[[Any, list[dict[str, Any]], list[dict[str, Any]]], dict[str, Any]],
    candidate_commit: str,
    attempt: int = 1,
    extra_env: dict[str, str] | None = None,
    evaluation_reports: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Discover documented pre-approved tools, run in an isolated workspace via Core, and verify."""
    req_caps, _deps = validate_task(
        task_id=task_spec["task_id"],
        project_id=task_spec["project_id"],
        kind=task_spec["kind"],
        title=task_spec["title"],
        objective=task_spec["objective"],
        acceptance_criteria=task_spec["acceptance_criteria"],
        priority=task_spec["priority"],
        requires_approval=task_spec["requires_approval"],
        max_attempts=task_spec["max_attempts"],
        actor_id=task_spec["actor_id"],
        required_capabilities=task_spec["required_capabilities"],
        depends_on=task_spec["depends_on"],
    )
    workspace, before_manifest = prepare_isolated_workspace(source_root, workspace_parent)
    bound = bind_project_toolchain(workspace, config=config, policy=policy, catalog=catalog)
    missing_caps = set(req_caps).difference(bound.bound_tools)
    if missing_caps:
        raise DocBindingError(
            "required task capabilities not bound: " + ", ".join(sorted(missing_caps))
        )

    capabilities = [tool.schema() for tool in bound.bound_tools.values()]
    allowed_tools = sorted(bound.bound_tools)
    tool_env = _sanitized_env(extra_env)
    bound_doc_target = safe_project_path(workspace, bound.doc_path)

    def invoke(name: str, args: dict[str, Any]) -> dict[str, Any]:
        tool = bound.bound_tools.get(name)
        if tool is None:
            raise ValueError("tool denied by policy")
        if not isinstance(args, dict):
            raise ValueError("tool arguments must be an object")
        if tool.kind == "command":
            if args:
                raise ValueError("command tool takes no dynamic arguments")
            proc = subprocess.run(
                list(tool.fixed_argv),
                cwd=workspace,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
                shell=False,
                env=tool_env,
            )
            return {
                "tool_id": tool.tool_id,
                "exit_code": proc.returncode,
                "stdout": proc.stdout[:_MAX_OUTPUT_CHARS],
                "stderr": proc.stderr[:_MAX_OUTPUT_CHARS],
            }
        if tool.kind == "read_file":
            if set(args) != {"relpath"}:
                raise ValueError("read_file requires relpath")
            _, raw, text = read_bounded_regular_file(workspace, args["relpath"])
            return {
                "relpath": args["relpath"],
                "sha256": hashlib.sha256(raw).hexdigest(),
                "content": text,
            }
        if tool.kind == "write_file":
            if not policy["allow_workspace_write"]:
                raise ValueError("workspace write denied by policy")
            if set(args) != {"relpath", "content"} or not isinstance(args["content"], str):
                raise ValueError("write_file requires relpath and string content")
            target = safe_project_path(workspace, args["relpath"])
            if target == bound_doc_target:
                raise ValueError("cannot overwrite bound project documentation")
            digest = _atomic_write_utf8(target, args["content"])
            return {
                "relpath": args["relpath"],
                "bytes": len(args["content"].encode("utf-8")),
                "sha256": digest,
            }
        raise ValueError("unsupported tool kind")

    base_sha256 = hashlib.sha256(
        json.dumps(before_manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    workflow = run_workflow(
        task_spec,
        provider,
        capabilities=capabilities,
        allowed_tools=allowed_tools,
        max_steps=bound.max_steps,
        invoke=invoke,
        base_sha256=base_sha256,
        policy_sha256=bound.policy_sha256,
    )

    after_manifest = snapshot_tree_manifest(source_root)
    source_invariant = after_manifest == before_manifest
    if policy["require_source_invariance"] and not source_invariant:
        raise DocBindingError("source project directory was modified")

    binding = ResultBinding(
        project_id=task_spec["project_id"],
        task_id=task_spec["task_id"],
        attempt=attempt,
        candidate=candidate_commit,
    )
    payload_obj = {
        "schema_version": "1",
        "binding": binding._asdict(),
        "doc_binding": {
            "doc_path": bound.doc_path,
            "doc_format": bound.doc_format,
            "doc_sha256": bound.doc_sha256,
            "discovered_commands": list(bound.discovered_commands),
            "bound_tools": allowed_tools,
            "policy_sha256": bound.policy_sha256,
            "config_sha256": bound.config_sha256,
        },
        "source_invariant": source_invariant,
        "workflow": workflow,
    }
    payload_bytes = (
        json.dumps(payload_obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    result_sha256 = hashlib.sha256(payload_bytes).hexdigest()
    verified_body = verify_result_body(binding, binding, payload_bytes, result_sha256)

    eval_summary = None
    if evaluation_reports is not None:
        validated = iteration_reports(evaluation_reports, attempt, candidate=candidate_commit)
        eval_summary = {"reports": validated, "both_passed": both_passed(validated)}

    return {
        "task_id": task_spec["task_id"],
        "workspace": str(workspace),
        "source_manifest_before": before_manifest,
        "source_manifest_after": after_manifest,
        "source_invariant": source_invariant,
        "doc_binding": payload_obj["doc_binding"],
        "workflow": workflow,
        "result_binding": binding._asdict(),
        "result_sha256": result_sha256,
        "result_bytes": verified_body,
        "evaluation": eval_summary,
    }
