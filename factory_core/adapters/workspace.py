"""Generic, read-only software workspace inventory capability."""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Any, Mapping

from factory_core.contracts import CapabilitySpec, ExecutionContext, RiskLevel


_EXCLUDED_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv",
    "__pycache__", ".pytest_cache", ".mypy_cache",
}
_SECRET_NAMES = (
    re.compile(r"^\.env(?:\..*)?$", re.IGNORECASE),
    re.compile(r"^(?:id_rsa|id_ed25519)(?:\.pub)?$", re.IGNORECASE),
    re.compile(r"^(?:secrets?|credentials?)(?:\..*)?$", re.IGNORECASE),
    re.compile(r".*\.(?:pem|key|p12|pfx)$", re.IGNORECASE),
)


def _is_secret_name(name: str) -> bool:
    return any(pattern.fullmatch(name) for pattern in _SECRET_NAMES)


class WorkspaceInventoryCapability:
    """List bounded file metadata without reading file contents or following symlinks."""

    spec = CapabilitySpec(
        name="workspace.files.inventory",
        version="1.0.0",
        description="List safe file metadata within the task's explicitly scoped software workspace",
        risk=RiskLevel.READ_ONLY,
        project_types=("software",),
    )

    def validate_arguments(self, arguments: Mapping[str, Any]) -> None:
        if set(arguments) - {"max_entries", "include_hidden"}:
            raise ValueError("unknown inventory arguments")
        maximum = arguments.get("max_entries", 200)
        hidden = arguments.get("include_hidden", False)
        if type(maximum) is not int or not 1 <= maximum <= 500:
            raise ValueError("max_entries must be between 1 and 500")
        if type(hidden) is not bool:
            raise ValueError("include_hidden must be boolean")

    def execute(self, arguments: Mapping[str, Any], context: ExecutionContext) -> Mapping[str, Any]:
        if context.project.root is None:
            raise ValueError("project root is required")
        root = Path(context.project.root)
        workspace = Path(context.workspace_root)
        if root.is_symlink() or workspace.is_symlink():
            raise PermissionError("workspace roots cannot be symlinks")
        root_real = root.resolve(strict=True)
        workspace_real = workspace.resolve(strict=True)
        if not root_real.is_relative_to(workspace_real):
            raise PermissionError("project root is outside the task workspace")
        if not root_real.is_dir() or not workspace_real.is_dir():
            raise ValueError("project and workspace roots must be directories")

        maximum = arguments.get("max_entries", 200)
        include_hidden = arguments.get("include_hidden", False)
        entries: list[dict[str, Any]] = []
        truncated = False
        for current, directories, filenames in os.walk(root_real, topdown=True, followlinks=False):
            current_path = Path(current)
            safe_dirs = []
            for name in sorted(directories):
                candidate = current_path / name
                if name in _EXCLUDED_DIRS or candidate.is_symlink():
                    continue
                if not include_hidden and name.startswith("."):
                    continue
                safe_dirs.append(name)
            directories[:] = safe_dirs

            for name in sorted(filenames):
                if _is_secret_name(name) or (not include_hidden and name.startswith(".")):
                    continue
                candidate = current_path / name
                try:
                    metadata = candidate.lstat()
                except OSError:
                    continue
                if not stat.S_ISREG(metadata.st_mode) or candidate.is_symlink():
                    continue
                relative = candidate.relative_to(root_real).as_posix()
                entries.append({
                    "path": relative,
                    "size_bytes": metadata.st_size,
                    "suffix": candidate.suffix.lower(),
                })
                if len(entries) >= maximum:
                    truncated = True
                    break
            if truncated:
                break

        return {
            "project_id": context.project.project_id,
            "project_type": context.project.project_type,
            "entries": entries,
            "entry_count": len(entries),
            "truncated": truncated,
            "contents_read": False,
            "symlinks_followed": False,
        }
