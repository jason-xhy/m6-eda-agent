"""Read-only inbox adapter for a dedicated private GitHub control repository.

Uses the user's authenticated GitHub CLI session. The public product repository
is never used as a task inbox because task manifests may contain private context.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from mac_orchestrator.task import (
    DEFAULT_REPOSITORY,
    OrchestratorTaskError,
    parse_cloud_task,
)

_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_BRANCH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$")
_LOGIN = re.compile(r"^[A-Za-z0-9-]{1,39}$")
_TASK_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,79}\.json$")
_SHA = re.compile(r"^[0-9a-f]{40}$")


class InboxError(RuntimeError):
    pass


@dataclass(frozen=True)
class GitHubInboxConfig:
    control_repository: str
    trusted_actor: str = "jason-xhy"
    control_branch: str = "main"
    task_repository: str = DEFAULT_REPOSITORY
    allowed_task_branches: tuple[str, ...] = ("main", "eda/h001-readonly-integration")
    max_tasks: int = 20

    def __post_init__(self):
        if not isinstance(self.control_repository, str) or not _REPOSITORY.fullmatch(self.control_repository):
            raise InboxError("invalid control repository")
        if not isinstance(self.task_repository, str) or not _REPOSITORY.fullmatch(self.task_repository):
            raise InboxError("invalid task repository")
        if not isinstance(self.trusted_actor, str) or not _LOGIN.fullmatch(self.trusted_actor):
            raise InboxError("invalid trusted GitHub actor")
        if (not isinstance(self.control_branch, str) or not _BRANCH.fullmatch(self.control_branch)
                or ".." in self.control_branch or "//" in self.control_branch
                or self.control_branch.startswith("/") or self.control_branch.endswith("/")):
            raise InboxError("invalid control branch")
        if type(self.max_tasks) is not int or not 1 <= self.max_tasks <= 50:
            raise InboxError("max_tasks must be between 1 and 50")


@dataclass(frozen=True)
class PendingTask:
    task: dict
    manifest_sha256: str
    source_commit_sha: str
    blob_sha: str
    path: str
    raw_manifest: bytes | None = field(default=None, repr=False, compare=False)


class GitHubContentsInbox:
    """Fetch declarative tasks from a private, actor-restricted GitHub repository."""

    def __init__(self, config: GitHubInboxConfig, *, gh_path: str | None = None,
                 timeout: int = 20):
        self.config = config
        self.gh_path = gh_path or shutil.which("gh") or ""
        self.timeout = timeout
        if not self.gh_path:
            raise InboxError("GitHub CLI (gh) not found")
        if not Path(self.gh_path).is_absolute():
            raise InboxError("GitHub CLI path must be absolute")
        if type(timeout) is not int or not 1 <= timeout <= 60:
            raise InboxError("timeout must be between 1 and 60 seconds")

    def _api_get(self, endpoint: str):
        """GET-only GitHub API helper. No token is passed in argv or printed."""
        result = subprocess.run(
            [self.gh_path, "api", endpoint],
            capture_output=True,
            text=True,
            timeout=self.timeout,
            check=False,
            shell=False,
            cwd="/",
        )
        if result.returncode != 0:
            raise InboxError("GitHub API request failed; check gh authentication and repository access")
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise InboxError("GitHub CLI returned invalid JSON") from exc

    def fetch_pending(self) -> list[PendingTask]:
        cfg = self.config

        # Confirm the active gh identity, repository privacy, and pinned branch.
        user = self._api_get("user")
        if not isinstance(user, dict) or user.get("login") != cfg.trusted_actor:
            raise InboxError("authenticated GitHub user does not match trusted actor")

        repo = self._api_get(f"repos/{cfg.control_repository}")
        if not isinstance(repo, dict) or repo.get("private") is not True:
            raise InboxError("control repository must be private")
        full_name = repo.get("full_name")
        if not isinstance(full_name, str) or full_name.lower() != cfg.control_repository.lower():
            raise InboxError("control repository identity mismatch")

        branch = self._api_get(
            f"repos/{cfg.control_repository}/branches/{quote(cfg.control_branch, safe='/')}"
        )
        if not isinstance(branch, dict) or not isinstance(branch.get("commit"), dict):
            raise InboxError("control branch metadata unavailable")
        branch_sha = branch["commit"].get("sha")
        if not isinstance(branch_sha, str) or not _SHA.fullmatch(branch_sha):
            raise InboxError("invalid control branch commit SHA")

        listing = self._api_get(
            f"repos/{cfg.control_repository}/contents/inbox?ref={quote(cfg.control_branch, safe='')}"
        )
        if not isinstance(listing, list):
            raise InboxError("control inbox must be a directory")
        files = [
            item for item in listing
            if isinstance(item, dict)
            and item.get("type") == "file"
            and isinstance(item.get("name"), str)
            and _TASK_FILE.fullmatch(item["name"])
        ]
        files.sort(key=lambda item: item["name"])
        if len(files) > cfg.max_tasks:
            raise InboxError("too many pending task manifests; process in smaller batches")

        pending: list[PendingTask] = []
        for item in files:
            name = item["name"]
            path = f"inbox/{name}"
            if item.get("path") != path:
                raise InboxError("unexpected inbox file path")
            blob_sha = item.get("sha")
            if not isinstance(blob_sha, str) or not _SHA.fullmatch(blob_sha):
                raise InboxError("invalid task blob SHA")

            content = self._api_get(
                f"repos/{cfg.control_repository}/contents/{path}?ref={quote(cfg.control_branch, safe='')}"
            )
            if (not isinstance(content, dict) or content.get("type") != "file"
                    or content.get("path") != path or content.get("sha") != blob_sha
                    or content.get("encoding") != "base64"):
                raise InboxError("task file metadata mismatch")
            encoded = content.get("content")
            if not isinstance(encoded, str):
                raise InboxError("task file content missing")
            try:
                raw = base64.b64decode("".join(encoded.split()), validate=True)
            except (ValueError, base64.binascii.Error) as exc:
                raise InboxError("task file is not valid base64") from exc
            if not raw or len(raw) > 32_768:
                raise InboxError("task manifest size invalid")

            commits = self._api_get(
                f"repos/{cfg.control_repository}/commits?path={quote(path, safe='/')}"
                f"&per_page=1&sha={quote(cfg.control_branch, safe='')}"
            )
            if not isinstance(commits, list) or not commits:
                raise InboxError("task source commit not found")
            source = commits[0]
            source_sha = source.get("sha")
            author = source.get("author") or {}
            committer = source.get("committer") or {}
            parents = source.get("parents") or []
            if not isinstance(source_sha, str) or not _SHA.fullmatch(source_sha):
                raise InboxError("invalid task source commit")
            if author.get("login") != cfg.trusted_actor or committer.get("login") != cfg.trusted_actor:
                raise InboxError("task commit was not authored and committed by the trusted actor")
            if not parents or not isinstance(parents[0], dict) or not _SHA.fullmatch(parents[0].get("sha", "")):
                raise InboxError("task source commit has no valid parent")

            try:
                task, digest = parse_cloud_task(
                    raw,
                    expected_repository=cfg.task_repository,
                    allowed_branches=cfg.allowed_task_branches,
                )
            except OrchestratorTaskError as exc:
                raise InboxError(f"task manifest rejected: {exc}") from exc

            # requested_by_commit records the control branch HEAD used as the
            # parent when this task file was committed; it cannot be the task's
            # own commit SHA because that would create a circular hash.
            if task["requested_by_commit"] != parents[0]["sha"]:
                raise InboxError("task parent commit does not match requested_by_commit")
            if f'{task["task_id"]}.json' != name:
                raise InboxError("task_id does not match inbox filename")

            pending.append(PendingTask(
                task=task,
                manifest_sha256=digest,
                source_commit_sha=source_sha,
                blob_sha=blob_sha,
                path=path,
                raw_manifest=raw,
            ))
        return pending
