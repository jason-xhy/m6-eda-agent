"""Create-only D004 result transport for an explicitly pinned private branch."""
import base64
import hashlib
import re
from urllib.parse import quote

from mac_companion.cloud_probe import ProbeError, github
from mac_orchestrator.github_inbox import GitHubInboxConfig
from mac_orchestrator.result_outbox import MAX_RESULT_BYTES, result_path
from mac_orchestrator.task import SHA


class PrivateGitHubOutbox:
    def __init__(self, repository, branch, actor, *, enabled=False, api=github):
        self.config = GitHubInboxConfig(repository, actor, branch)
        self.enabled = enabled is True
        self.api = api

    def _call(self, method, path, payload=None):
        try:
            return self.api(method, path, payload)
        except (ProbeError, ValueError, OSError) as exc:
            raise OSError("D004 GitHub transport failed") from exc

    def _target(self, path):
        match = re.fullmatch(r"outbox/b/([A-Za-z0-9][A-Za-z0-9_.-]{2,79})/attempt-([1-9][0-9]{0,18})\.json",
                             path) if isinstance(path, str) else None
        if not self.enabled:
            raise OSError("D004 GitHub outbox is disabled")
        if not match or int(match[2]) > 2**63 - 1 or result_path(match[1], int(match[2])) != path:
            raise OSError("invalid D004 result path")
        config = self.config
        prefix = f"repos/{config.control_repository}"
        user = self._call("GET", "user")
        repo = self._call("GET", prefix)
        if (not isinstance(user, dict) or user.get("login") != config.trusted_actor
                or not isinstance(repo, dict) or repo.get("private") is not True
                or repo.get("full_name") != config.control_repository):
            raise OSError("D004 GitHub target identity could not be verified")
        ref = self._call("GET", f"{prefix}/branches/{quote(config.control_branch, safe='')}")
        try:
            commit = ref["commit"]["sha"]
            if ref["name"] != config.control_branch or not SHA.fullmatch(commit):
                raise ValueError("branch identity mismatch")
        except (KeyError, TypeError, ValueError) as exc:
            raise OSError("D004 GitHub branch could not be verified") from exc
        return prefix, commit

    def read(self, path):
        prefix, commit = self._target(path)
        try:
            tree_sha = self._call("GET", f"{prefix}/git/commits/{commit}")["tree"]["sha"]
            if not SHA.fullmatch(tree_sha):
                raise ValueError("invalid tree digest")
            listing = self._call("GET", f"{prefix}/git/trees/{tree_sha}?recursive=1")
            if (listing["sha"] != tree_sha or listing["truncated"] is not False
                    or not isinstance(listing["tree"], list)):
                raise ValueError("incomplete Git tree")
            entries = [entry for entry in listing["tree"] if entry["path"] == path]
            if not entries:
                return None
            if (len(entries) != 1 or entries[0]["type"] != "blob"
                    or entries[0]["mode"] != "100644" or not SHA.fullmatch(entries[0]["sha"])):
                raise ValueError("unexpected result object")
            item = self._call("GET", f"{prefix}/contents/{quote(path, safe='/')}?ref={commit}")
            if (item["type"] != "file" or item["path"] != path or item["sha"] != entries[0]["sha"]
                    or item["encoding"] != "base64" or type(item["size"]) is not int
                    or not 0 < item["size"] <= MAX_RESULT_BYTES
                    or len(item["content"]) > MAX_RESULT_BYTES * 2):
                raise ValueError("invalid result content metadata")
            wire = base64.b64decode("".join(item["content"].split()), validate=True)
            blob = hashlib.sha1(f"blob {len(wire)}\0".encode("ascii") + wire, usedforsecurity=False)
            if len(wire) != item["size"] or blob.hexdigest() != item["sha"]:
                raise ValueError("invalid result blob")
            return wire
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise OSError("D004 GitHub result cannot be verified") from exc

    def create(self, path, wire):
        if not isinstance(wire, bytes) or not 0 < len(wire) <= MAX_RESULT_BYTES:
            raise OSError("invalid result bytes")
        prefix, _ = self._target(path)
        # Omitting sha is mandatory. GitHub rejects an existing file instead
        # of replacing it, including after a racing create.
        self._call("PUT", f"{prefix}/contents/{quote(path, safe='/')}", {
            "branch": self.config.control_branch, "message": "Record D004 B attempt evidence",
            "content": base64.b64encode(wire).decode("ascii"),
        })
