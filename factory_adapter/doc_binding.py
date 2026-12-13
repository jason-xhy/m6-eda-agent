"""Bind project documentation safely to pre-approved fixed-argv tools.

Implements four-way separation outside ``factory_core``:
1. Capability: code-defined ``ApprovedTool`` catalog with immutable ``fixed_argv``.
2. Data: bounded passive reads of project documentation inside project root.
3. Policy: declarative allowlist, step budget, and workspace/source constraints.
4. Configuration: selects doc path, format, and a subset of policy-approved tools.

Unknown, unapproved, or shell-metacharacter commands in documentation fail closed.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Sequence

_TOOL_ID = re.compile(r"^[a-z][a-z0-9_.-]{1,63}$")
_UNSAFE_SHELL = re.compile(r"[|;&$`><\r\n]")
_BACKTICK = re.compile(r"`([^`\r\n]+)`")
_FENCE = re.compile(r"^\s*```([A-Za-z0-9_+-]*)\s*$")
_MAKE_TARGET = re.compile(r"^[A-Za-z0-9_.-]+\s*:")
_LABELED_LINE = re.compile(
    r"^\s*(?:[-*]\s*)?(?:test|build|check|command|entry|测试入口|构建入口为?|回归入口为?|启动工件使用)\s*[:：]?\s*(.+)$",
    re.IGNORECASE,
)
_KNOWN_BARE_COMMANDS = frozenset({
    "sh", "bash", "zsh", "make", "pytest", "npm", "curl", "wget",
    "rm", "sudo", "eval", "exec", "arbitrary_shell", "shell_exec",
})
_TOOL_MODES = frozenset({"read_only", "workspace_write"})
_TOOL_KINDS = frozenset({"command", "read_file", "write_file"})
_DOC_FORMATS = frozenset({"auto", "markdown", "makefile", "pyproject"})
_MAX_DOC_BYTES = 64 * 1024


class DocBindingError(ValueError):
    """Raised when project documentation, config, or policy violates fail-closed rules."""


@dataclass(frozen=True)
class ApprovedTool:
    """Pre-approved capability descriptor owned by trusted host code."""

    tool_id: str
    description: str
    fixed_argv: tuple[str, ...] = ()
    doc_commands: tuple[str, ...] = ()
    mode: str = "read_only"
    kind: str = "command"
    parameters: dict[str, Any] | None = None

    def schema(self) -> dict[str, Any]:
        params = self.parameters if self.parameters is not None else {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        }
        return {
            "name": self.tool_id,
            "description": self.description,
            "parameters": params,
        }


@dataclass(frozen=True)
class BoundToolchain:
    """Immutable result of binding documented commands to pre-approved tools."""

    doc_path: str
    doc_format: str
    doc_sha256: str
    discovered_commands: tuple[str, ...]
    bound_tools: dict[str, ApprovedTool]
    policy_sha256: str
    config_sha256: str
    max_steps: int


def _canonical_sha256(value: Any) -> str:
    raw = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def safe_project_path(root: Path, relpath: str) -> Path:
    """Resolve a relative path strictly inside ``root`` without crossing symlinks."""
    if not isinstance(root, Path) or root.is_symlink() or not root.is_dir():
        raise DocBindingError("project root must be a real directory")
    if (not isinstance(relpath, str) or not relpath or "\\" in relpath
            or "\x00" in relpath or relpath.startswith("/")
            or relpath.endswith("/") or "//" in relpath):
        raise DocBindingError("invalid relative project path")
    pure = PurePosixPath(relpath)
    if not pure.parts or pure.is_absolute() or any(part in ("", ".", "..") for part in pure.parts):
        raise DocBindingError("path traversal rejected")
    resolved_root = root.resolve()
    current = root
    for part in pure.parts:
        current = current / part
        if current.is_symlink():
            raise DocBindingError("symlinks are forbidden inside project workspace")
    resolved = current.resolve()
    if resolved_root not in resolved.parents:
        raise DocBindingError("resolved path escapes project root")
    return current


def read_bounded_regular_file(
    root: Path, relpath: str, *, max_bytes: int = _MAX_DOC_BYTES
) -> tuple[Path, bytes, str]:
    """Read a regular UTF-8 file inside ``root`` without following symlinks."""
    path = safe_project_path(root, relpath)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise DocBindingError(f"cannot open project file {relpath!r}") from exc
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise DocBindingError("expected a regular project file")
    with os.fdopen(fd, "rb") as stream:
        raw = stream.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise DocBindingError("project file exceeds size bound")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DocBindingError("project file must be valid UTF-8") from exc
    return path, raw, text


def _normalize_command(raw_command: str) -> str:
    if not isinstance(raw_command, str) or not raw_command.strip():
        raise DocBindingError("empty documented command")
    if _UNSAFE_SHELL.search(raw_command):
        raise DocBindingError(f"unsafe shell syntax rejected: {raw_command!r}")
    try:
        tokens = shlex.split(raw_command)
    except ValueError as exc:
        raise DocBindingError(f"malformed documented command: {raw_command!r}") from exc
    if not tokens:
        raise DocBindingError("empty documented command")
    return " ".join(tokens)


def validate_catalog(catalog: Sequence[ApprovedTool]) -> tuple[dict[str, ApprovedTool], dict[str, str]]:
    """Validate pre-approved tools and build an unambiguous doc-command index."""
    if not catalog:
        raise DocBindingError("approved tool catalog cannot be empty")
    tools: dict[str, ApprovedTool] = {}
    command_index: dict[str, str] = {}
    for entry in catalog:
        if not isinstance(entry, ApprovedTool):
            raise DocBindingError("catalog entries must be ApprovedTool instances")
        if not isinstance(entry.tool_id, str) or not _TOOL_ID.fullmatch(entry.tool_id):
            raise DocBindingError(f"invalid tool_id: {entry.tool_id!r}")
        if not isinstance(entry.description, str) or not entry.description.strip():
            raise DocBindingError(f"missing description for tool {entry.tool_id}")
        if entry.mode not in _TOOL_MODES or entry.kind not in _TOOL_KINDS:
            raise DocBindingError(f"invalid mode/kind for tool {entry.tool_id}")
        if entry.tool_id in tools:
            raise DocBindingError(f"duplicate tool_id in catalog: {entry.tool_id}")
        if entry.kind == "command":
            if (not entry.fixed_argv
                    or not all(isinstance(arg, str) and arg for arg in entry.fixed_argv)):
                raise DocBindingError(f"command tool requires non-empty fixed_argv: {entry.tool_id}")
            if not entry.doc_commands:
                raise DocBindingError(f"command tool requires doc_commands: {entry.tool_id}")
            for cmd in entry.doc_commands:
                normalized = _normalize_command(cmd)
                if normalized in command_index:
                    raise DocBindingError(f"ambiguous doc command mapping: {normalized!r}")
                command_index[normalized] = entry.tool_id
        elif entry.fixed_argv or entry.doc_commands:
            raise DocBindingError(f"non-command tool cannot define argv/doc_commands: {entry.tool_id}")
        elif entry.kind == "read_file" and entry.mode != "read_only":
            raise DocBindingError(f"read_file tool must be read_only: {entry.tool_id}")
        elif entry.kind == "write_file" and entry.mode != "workspace_write":
            raise DocBindingError(f"write_file tool must be workspace_write: {entry.tool_id}")
        tools[entry.tool_id] = entry
    return tools, command_index


def validate_policy(policy: dict[str, Any], catalog: Mapping[str, ApprovedTool]) -> dict[str, Any]:
    """Validate declarative adapter policy without allowing unknown tools or hidden expansion."""
    expected_keys = {
        "schema", "allowed_tools", "max_steps",
        "allow_workspace_write", "require_source_invariance",
    }
    if not isinstance(policy, dict) or set(policy) != expected_keys:
        raise DocBindingError("invalid adapter policy schema")
    if policy["schema"] != "factory-adapter-policy-v1":
        raise DocBindingError("unsupported adapter policy schema")
    allowed = policy["allowed_tools"]
    if (not isinstance(allowed, list) or not allowed
            or any(not isinstance(item, str) or item not in catalog for item in allowed)
            or len(set(allowed)) != len(allowed)):
        raise DocBindingError("invalid policy allowed_tools")
    steps = policy["max_steps"]
    if type(steps) is not int or not 1 <= steps <= 20:
        raise DocBindingError("invalid policy max_steps")
    allow_write = policy["allow_workspace_write"]
    invariant = policy["require_source_invariance"]
    if type(allow_write) is not bool or type(invariant) is not bool:
        raise DocBindingError("policy booleans must be explicit bool values")
    if not allow_write and any(catalog[name].mode == "workspace_write" for name in allowed):
        raise DocBindingError("workspace_write tool requires allow_workspace_write=True")
    return {
        "schema": "factory-adapter-policy-v1",
        "allowed_tools": sorted(allowed),
        "max_steps": steps,
        "allow_workspace_write": allow_write,
        "require_source_invariance": invariant,
    }


def validate_config(
    config: dict[str, Any], policy: Mapping[str, Any], catalog: Mapping[str, ApprovedTool]
) -> dict[str, Any]:
    """Validate runtime selection config; config can only narrow policy, never expand it."""
    expected_keys = {"schema", "doc_path", "doc_format", "selected_tools", "max_steps"}
    if not isinstance(config, dict) or set(config) != expected_keys:
        raise DocBindingError("invalid adapter config schema")
    if config["schema"] != "factory-adapter-config-v1":
        raise DocBindingError("unsupported adapter config schema")
    doc_path = config["doc_path"]
    if not isinstance(doc_path, str) or not doc_path:
        raise DocBindingError("invalid config doc_path")
    doc_format = config["doc_format"]
    if not isinstance(doc_format, str) or doc_format not in _DOC_FORMATS:
        raise DocBindingError("unsupported config doc_format")
    selected = config["selected_tools"]
    if (not isinstance(selected, list) or not selected
            or any(not isinstance(item, str) for item in selected)
            or len(set(selected)) != len(selected)):
        raise DocBindingError("invalid config selected_tools")
    allowed_set = set(policy["allowed_tools"])
    if not set(selected).issubset(allowed_set) or not set(selected).issubset(catalog):
        raise DocBindingError("configuration cannot expand policy permissions")
    steps = config["max_steps"]
    if type(steps) is not int or not 1 <= steps <= policy["max_steps"]:
        raise DocBindingError("configuration max_steps exceeds policy")
    return {
        "schema": "factory-adapter-config-v1",
        "doc_path": doc_path,
        "doc_format": doc_format,
        "selected_tools": sorted(selected),
        "max_steps": steps,
    }


def _detect_format(doc_path: str, doc_format: str) -> str:
    if doc_format != "auto":
        return doc_format
    name = Path(doc_path).name
    suffix = Path(doc_path).suffix.lower()
    if name == "Makefile" or suffix == ".mk":
        return "makefile"
    if name == "pyproject.toml":
        return "pyproject"
    if suffix == ".md":
        return "markdown"
    raise DocBindingError(f"cannot infer documentation format for {doc_path!r}")


def _is_command_backtick(snippet: str) -> bool:
    stripped = snippet.strip()
    if not stripped:
        return False
    if " " in stripped or "\t" in stripped or _UNSAFE_SHELL.search(stripped):
        return True
    return stripped in _KNOWN_BARE_COMMANDS


def _parse_markdown(text: str) -> list[str]:
    candidates: list[str] = []
    in_fence = False
    fence_lang = ""
    for line in text.splitlines():
        fence_match = _FENCE.match(line)
        if fence_match:
            if not in_fence:
                in_fence = True
                fence_lang = fence_match.group(1).lower()
            else:
                in_fence = False
                fence_lang = ""
            continue
        if in_fence:
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and fence_lang in {"", "sh", "bash", "shell", "zsh"}:
                candidates.append(stripped)
            continue
        found_backticks = [match.strip() for match in _BACKTICK.findall(line) if _is_command_backtick(match)]
        if found_backticks:
            candidates.extend(found_backticks)
            continue
        labeled = _LABELED_LINE.match(line)
        if labeled:
            clause = labeled.group(1).strip().rstrip("。.,;")
            if clause:
                candidates.append(clause)
    return candidates


def _parse_makefile(text: str) -> list[str]:
    candidates: list[str] = []
    in_target = False
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith("\t") and in_target:
            recipe = line[1:].strip().lstrip("@-+")
            if recipe:
                candidates.append(recipe)
            continue
        if _MAKE_TARGET.match(line):
            in_target = True
        else:
            in_target = False
    return candidates


def _parse_pyproject(text: str) -> list[str]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise DocBindingError("invalid pyproject.toml documentation") from exc
    factory_cfg = data.get("tool", {}).get("factory")
    if not isinstance(factory_cfg, dict):
        return []
    candidates: list[str] = []
    for key in ("build_command", "test_command", "audit_command", "entry_command"):
        if key in factory_cfg:
            value = factory_cfg[key]
            if not isinstance(value, str):
                raise DocBindingError(f"invalid pyproject [tool.factory].{key} value")
            candidates.append(value)
    return candidates


def discover_documented_commands(
    project_root: Path, doc_relpath: str, *, doc_format: str = "auto"
) -> tuple[str, str, tuple[str, ...]]:
    """Safely read ``doc_relpath`` and extract normalized command candidates."""
    _, raw, text = read_bounded_regular_file(project_root, doc_relpath)
    resolved_format = _detect_format(doc_relpath, doc_format)
    if resolved_format == "markdown":
        raw_candidates = _parse_markdown(text)
    elif resolved_format == "makefile":
        raw_candidates = _parse_makefile(text)
    else:
        raw_candidates = _parse_pyproject(text)
    normalized: list[str] = []
    for candidate in raw_candidates:
        norm = _normalize_command(candidate)
        if norm not in normalized:
            normalized.append(norm)
    return resolved_format, hashlib.sha256(raw).hexdigest(), tuple(normalized)


def bind_project_toolchain(
    project_root: Path,
    *,
    config: dict[str, Any],
    policy: dict[str, Any],
    catalog: Sequence[ApprovedTool],
) -> BoundToolchain:
    """Bind documented commands strictly to pre-approved tools permitted by policy/config."""
    tools, command_index = validate_catalog(catalog)
    clean_policy = validate_policy(policy, tools)
    clean_config = validate_config(config, clean_policy, tools)
    resolved_format, doc_sha256, discovered = discover_documented_commands(
        project_root, clean_config["doc_path"], doc_format=clean_config["doc_format"]
    )
    if not discovered:
        raise DocBindingError("no documented commands found in project documentation")

    selected_set = set(clean_config["selected_tools"])
    bound: dict[str, ApprovedTool] = {}
    for command in discovered:
        tool_id = command_index.get(command)
        if tool_id is None:
            raise DocBindingError(f"unapproved documented command rejected: {command!r}")
        if tool_id not in selected_set:
            raise DocBindingError(f"documented command requires unselected tool: {tool_id}")
        bound[tool_id] = tools[tool_id]

    for tool_id in clean_config["selected_tools"]:
        if tools[tool_id].kind in {"read_file", "write_file"}:
            bound[tool_id] = tools[tool_id]

    return BoundToolchain(
        doc_path=clean_config["doc_path"],
        doc_format=resolved_format,
        doc_sha256=doc_sha256,
        discovered_commands=discovered,
        bound_tools=bound,
        policy_sha256=_canonical_sha256(clean_policy),
        config_sha256=_canonical_sha256(clean_config),
        max_steps=clean_config["max_steps"],
    )
