"""No-OCR ChatGPT web adapters over an explicitly supplied Playwright Page."""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from urllib.parse import urlsplit

from d004_contract.receipt_scope import ReceiptSourceV1, attempt_scope, observation

_CHAT_ID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_USER_MESSAGES = '[data-message-author-role="user"]'
_NOT_SENT = {"schema_version": "1", "outcome": "not_sent"}


def _path(url):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.netloc != "chatgpt.com"
            or parsed.query or parsed.fragment):
        return None
    return parsed.path


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ChatWeb:
    """Access a dedicated normal-Chat tab without navigating or opening new tabs.

    Ordinary Chat submission is held pending trusted isolation, delivery
    correlation and result provenance. Read-only observation still requires
    independently reviewed selectors for tool results and turn completion.
    The tool selector must identify native tool payloads, never model prose.
    The constructor keeps the previous sender arguments for local callers.
    """

    def __init__(self, page, *, authorized, composer, send, native_receipts, turn_complete,
                 enabled=False, clock=time.time):
        self.page = page
        self.native_receipts = native_receipts
        self.turn_complete = turn_complete
        self.enabled = enabled is True
        self.clock = clock

    def _remaining(self, deadline):
        remaining = deadline - self.clock()
        if not math.isfinite(remaining) or remaining <= 0:
            raise TimeoutError("D004 Chat deadline passed")
        return max(1, min(int(remaining * 1000), 3_000))

    def submit(self, *, task_id, message_id, prompt, deadline, attempt,
               manifest_sha256, source_commit_sha):
        """Preserve the dispatch callback shape while the route is held."""
        return dict(_NOT_SENT)

    def read_result(self, binding, deadline):
        """Read visible receipts for diagnostics; selectors cannot cover a whole turn."""
        if not self.enabled or not self.native_receipts or not self.turn_complete:
            return None
        try:
            ref = binding["session_ref"]
            if not _CHAT_ID.fullmatch(ref) or _path(self.page.url) != f"/c/{ref}":
                return None
            posted = self.page.locator(_USER_MESSAGES)
            completed = self.page.locator(self.turn_complete)
            if (posted.count() != 1 or completed.count() != 1 or not completed.is_visible()
                    or _sha(posted.inner_text(timeout=self._remaining(deadline))) != binding["prompt_sha256"]):
                return None
            nodes = self.page.locator(self.native_receipts)
            if nodes.count() > 500:
                raise ValueError("too many Chat tool results")
            records = []
            for node in nodes.all():
                if not node.is_visible():
                    return None
                text = node.inner_text(timeout=self._remaining(deadline))
                if len(text) > 24_000:
                    raise ValueError("oversized Chat tool result")
                result = json.loads(text)
                if not isinstance(result, dict) or "d004_receipt" not in result:
                    return None
                records.append(result["d004_receipt"])
            self._remaining(deadline)
            if _path(self.page.url) != f"/c/{ref}":
                return None
            report = observation(binding, records)
            return {"schema_version": "1", "visible_receipts": report} if report is not None else None
        except Exception as exc:
            raise OSError("D004 Chat tool evidence could not be read") from exc


class MacReceiptReader:
    """Adapt an A-owned receipt source to the native result reader callback."""

    def __init__(self, read_receipts: ReceiptSourceV1, *, enabled=False, clock=time.time):
        self.read_receipts = read_receipts
        self.enabled = enabled is True
        self.clock = clock

    def __call__(self, binding, deadline):
        if not self.enabled or self.clock() >= deadline:
            return None
        scope = attempt_scope(*(binding[field] for field in
                                ("task_id", "attempt", "manifest_sha256", "source_commit_sha")))
        try:
            rows = self.read_receipts(scope)
            if self.clock() >= deadline:
                return None
            return observation(binding, rows)
        except (ValueError, OSError) as exc:
            raise OSError("D004 Mac tool evidence could not be read") from exc
