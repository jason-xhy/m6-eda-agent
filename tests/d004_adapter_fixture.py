"""UI and private GitHub fixtures with no external communication."""
import base64
import hashlib
import json
from unittest.mock import Mock

from mac_orchestrator.chat_web import _USER_MESSAGES

CHAT_ID = "00000000-0000-4000-8000-00000000d004"
BRANCH = "test/d004"
REPO = "fixture/control"
APP = "asdk_app_fixture"
EXCHANGE = "exchange-fixture"


def native_turn(session, prompt, receipt):
    def message(id_, role, **other):
        return {"id": id_, "author": {"role": role},
                "metadata": {"turn_exchange_id": EXCHANGE},
                "status": "finished_successfully", **other}

    user = message("user", "user", content={
        "content_type": "text", "parts": [f"[$m6-companion](app://{APP}) {prompt}"],
    })
    tool = message("tool", "tool", content={
        "content_type": "code", "text": json.dumps({"d004_receipt": receipt}),
    })
    tool["author"]["name"] = "api_tool.call_tool"
    tool["metadata"].update({"parent_id": "call", "invoked_resource": {
        "app_name": "M6 Companion", "contains_mcp_source": True,
    }})
    return {"conversation_id": session, "current_node": "final",
            "page_info": {"has_previous_page": False, "has_next_page": False},
            "messages": [user, message("call", "assistant", recipient="api_tool.call_tool"),
                         tool, message("final", "assistant", recipient="all", end_turn=True)]}


class Page:
    def __init__(self):
        self.url = "https://chatgpt.com/"
        self.prompt = ""
        self.posted = []
        self.receipts = []
        self.composer = Mock()
        self.composer.count.return_value = 1
        self.composer.is_visible.return_value = True
        self.composer.evaluate.side_effect = lambda _: self.prompt
        self.composer.fill.side_effect = self.fill
        self.send = Mock()
        self.send.count.return_value = 1
        self.send.is_visible.return_value = True
        self.send.is_enabled.return_value = True
        self.send.click.side_effect = self.click
        self.done = Mock()
        self.done.count.return_value = 1
        self.done.is_visible.return_value = True
        self.wait_for_url = Mock()

    def fill(self, value, **_):
        self.prompt = value

    def click(self, **_):
        self.posted.append(self.prompt)
        self.url = f"https://chatgpt.com/c/{CHAT_ID}"

    def locator(self, selector):
        if selector == "compose":
            return self.composer
        if selector == "send":
            return self.send
        if selector == "native":
            return Nodes(self.receipts)
        if selector == "done":
            return self.done
        if selector == _USER_MESSAGES:
            return Nodes(self.posted)
        raise AssertionError(selector)


class Nodes:
    def __init__(self, values):
        self.values = values

    def count(self):
        return len(self.values)

    def inner_text(self, **_):
        return self.values[0]

    def is_visible(self):
        return True

    def all(self):
        return [Nodes([value]) for value in self.values]


class GitHub:
    def __init__(self, path):
        self.path = path
        self.wire = None
        self.private = True
        self.login = "fixture"
        self.truncated = False
        self.branch = BRANCH
        self.file_mode = "100644"
        self.writes = []

    def __call__(self, method, endpoint, body):
        root = f"repos/{REPO}"
        if endpoint == "user":
            return {"login": self.login}
        if endpoint == root:
            return {"full_name": REPO, "private": self.private}
        if endpoint == f"{root}/branches/test%2Fd004":
            return {"name": self.branch, "commit": {"sha": "a" * 40}}
        if endpoint == f"{root}/git/commits/" + "a" * 40:
            return {"tree": {"sha": "b" * 40}}
        if endpoint == f"{root}/git/trees/" + "b" * 40 + "?recursive=1":
            entry = {"path": self.path, "type": "blob", "mode": self.file_mode, "sha": self.blob()}
            return {"sha": "b" * 40, "truncated": self.truncated,
                    "tree": [] if self.wire is None else [entry]}
        target = f"{root}/contents/{self.path}"
        if method == "PUT" and endpoint == target:
            assert "sha" not in body
            assert body["branch"] == BRANCH
            self.writes.append(body)
            if self.wire is not None:
                raise FileExistsError
            self.wire = base64.b64decode(body["content"], validate=True)
            return {}
        if endpoint == target + "?ref=" + "a" * 40:
            return {"type": "file", "path": self.path, "sha": self.blob(), "encoding": "base64",
                    "size": len(self.wire), "content": base64.b64encode(self.wire).decode()}
        raise AssertionError((method, endpoint))

    def blob(self):
        if self.wire is None:
            return None
        return hashlib.sha1(f"blob {len(self.wire)}\0".encode() + self.wire,
                            usedforsecurity=False).hexdigest()
