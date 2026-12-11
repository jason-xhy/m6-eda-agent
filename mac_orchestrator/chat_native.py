"""Read completed D004 tool evidence from an authenticated ChatGPT conversation."""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
from urllib.parse import urlsplit

from mac_orchestrator.receipt_scope import HEX, attempt_scope, digest, observation, validate_calls
from mac_orchestrator.result_contract import CompleteChatObservation, native_request_digest
from mac_orchestrator.task import ALLOWED_TOOLS

_ORIGIN = "https://chatgpt.com"
_CHAT_ID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_APP_ID = re.compile(r"asdk_app_[A-Za-z0-9_]{1,128}")
_NATIVE_TOOL = "api_tool.call_tool"
_FINISHED = "finished_successfully"
_MAX_BODY = 2_000_000
_MAX_TOOL_TEXT = 48_000
_MAX_MESSAGES = 2_100


def _qualified_session(value):
    return isinstance(value, str) and _CHAT_ID.fullmatch(value) is not None


def _remaining(deadline, clock):
    duration = deadline - clock()
    return min(3000, max(1, int(duration * 1000))) if math.isfinite(duration) and duration > 0 else 0


def read_page_conversation(page, session_ref, deadline, *, clock=time.time):
    """Observe the exact GET performed by an already-open conversation page.

    This caller-owned browser session supplies authentication. No credential
    extraction, separate API client, draft editing, or message submission.
    """
    if not _qualified_session(session_ref):
        raise OSError("Invalid Chat conversation ID")
    page_url = f"{_ORIGIN}/c/{session_ref}"
    timeout = _remaining(deadline, clock)
    if not timeout or page.url != page_url:
        return None

    def expected(response):
        target = urlsplit(response.url)
        return (response.request.method == "GET" and target.scheme == "https"
                and target.netloc == "chatgpt.com" and not target.fragment
                and target.path == f"/backend-api/conversations/{session_ref}")

    try:
        with page.expect_response(expected, timeout=timeout) as pending:
            page.reload(wait_until="domcontentloaded", timeout=timeout)
        response = pending.value
        if (not expected(response) or response.status != 200 or page.url != page_url
                or not (response.header_value("content-type") or "").lower().startswith("application/json")):
            raise ValueError("Unexpected Chat conversation response")
        body = response.body()
        if not isinstance(body, bytes) or not 0 < len(body) <= _MAX_BODY:
            raise ValueError("Oversized or invalid Chat conversation response")
        parsed = json.loads(body)
    except Exception as exc:
        raise OSError("Chat conversation could not be read") from exc
    if not _remaining(deadline, clock) or page.url != page_url:
        return None
    return parsed


def _role(message):
    return message.get("author", {}).get("role")


def _exchange(message):
    return message.get("metadata", {}).get("turn_exchange_id")


def _check_prompt(user, binding, app_id):
    content = user.get("content", {})
    parts = content.get("parts") if isinstance(content, dict) else None
    if (not isinstance(content, dict) or user.get("status") != _FINISHED or content.get("content_type") != "text"
            or not isinstance(parts, list) or len(parts) != 1 or not isinstance(parts[0], str)
            or len(parts[0]) > 20_000):
        raise OSError("Unexpected Chat user prompt shape")
    # Chat serializes the attached plugin as a leading link in the native
    # message. Its renderer adds exactly one space after that attachment.
    prefix = f"[$m6-companion](app://{app_id}) "
    prompt = parts[0].removeprefix(prefix)
    if hashlib.sha256(prompt.encode("utf-8")).hexdigest() != binding["prompt_sha256"]:
        raise OSError("Chat prompt differs from the delivered bootstrap")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate native result key")
        result[key] = value
    return result


def _tool_result(record):
    resource = record.get("metadata", {}).get("invoked_resource")
    content = record.get("content", {})
    text = content.get("text") if isinstance(content, dict) else None
    if (record.get("status") != _FINISHED or not isinstance(resource, dict)
            or resource.get("app_name") != "M6 Companion" or resource.get("contains_mcp_source") is not True
            or not isinstance(content, dict) or content.get("content_type") != "code" or not isinstance(text, str)
            or len(text) > _MAX_TOOL_TEXT):
        raise OSError("Unverified Companion tool result envelope")
    try:
        result = json.loads(text, object_pairs_hook=_unique_object)
    except ValueError as exc:
        raise OSError("Invalid Companion tool result JSON") from exc
    if not isinstance(result, dict) or "d004_receipt" not in result:
        raise OSError("Native tool response has no D004 receipt")
    receipt = result.pop("d004_receipt")
    return receipt, result


def inspect_native_turn(conversation, binding, app_id):
    """Return a scoped observation and unexpected tool authors for diagnostics.

    Only the production reader may feed collection and it rejects any extra
    tool record. This projection allows reporting a matched Companion pair
    without claiming that the entire Chat turn complied with the tool policy.
    """
    report, unexpected, _, _ = _inspect_native_turn(conversation, binding, app_id)
    return report, unexpected


def compare_sealed_native_turn(conversation, binding, app_id, *, read_snapshot):
    """Compare offline result objects against A's closed ledger without writing."""
    report, unexpected, _, outcomes = _inspect_native_turn(
        conversation, binding, app_id, require_complete=True)
    if unexpected:
        raise OSError("Unexpected native tool record in the completed Chat turn")
    if report is None:
        return None
    scope = attempt_scope(*(binding[field] for field in
                            ("task_id", "attempt", "manifest_sha256", "source_commit_sha")))
    snapshot = read_snapshot(scope)
    if snapshot is None:
        return None
    receipts = observation(binding, [receipt for receipt, _ in snapshot])
    if receipts is None:
        raise OSError("Chat tool results have no corresponding sealed admissions")
    try:
        chat_calls = validate_calls(report["calls"], ALLOWED_TOOLS, 500)
        mac_calls = validate_calls(receipts["calls"], ALLOWED_TOOLS, 500)
        chat_hashes = {receipt["call"]["call_id_sha256"]: digest(result)
                       for receipt, result in outcomes}
    except (TypeError, ValueError, RecursionError) as exc:
        raise OSError("Invalid complete D004 result evidence") from exc
    mac_hashes = {receipt["call"]["call_id_sha256"]: sha for receipt, sha in snapshot}
    if (chat_calls != mac_calls
            or any(not isinstance(sha, str) or not HEX.fullmatch(sha) for sha in mac_hashes.values())
            or chat_hashes != mac_hashes):
        raise OSError("Native result objects differ from sealed D004 admissions")
    return {"schema_version": "1", "scope": scope,
            "calls": [dict(chat_calls[key], result_sha256=chat_hashes[key]) for key in sorted(chat_calls)]}


def _inspect_native_turn(conversation, binding, app_id, *, require_complete=False):
    if (not isinstance(conversation, dict) or not isinstance(app_id, str) or not _APP_ID.fullmatch(app_id)
            or conversation.get("conversation_id") != binding["session_ref"]):
        raise OSError("Chat conversation does not match the bound session")
    page = conversation.get("page_info")
    if not isinstance(page, dict) or any(page.get(key) is not False for key in
                                         ("has_previous_page", "has_next_page")):
        return None, (), None, ()
    messages = conversation.get("messages")
    if not isinstance(messages, list) or not 1 <= len(messages) <= _MAX_MESSAGES:
        raise OSError("Invalid Chat conversation message list")
    positions = {}
    for index, message in enumerate(messages):
        if (not isinstance(message, dict) or not isinstance(message.get("id"), str)
                or not message["id"] or message["id"] in positions
                or not isinstance(message.get("author"), dict)
                or not isinstance(message.get("metadata"), dict)):
            raise OSError("Invalid or duplicate Chat message")
        positions[message["id"]] = index
    users = [i for i, m in enumerate(messages) if _role(m) == "user"]
    if len(users) != 1:
        raise OSError("Expected exactly one bootstrap user message")
    user_index = users[0]
    user, final = messages[user_index], messages[-1]
    _check_prompt(user, binding, app_id)
    exchange = _exchange(user)
    if not isinstance(exchange, str) or not exchange:
        raise OSError("Missing native Chat turn identity")
    if (final["id"] != conversation.get("current_node") or _role(final) != "assistant"
            or final.get("recipient") != "all" or final.get("status") != _FINISHED
            or final.get("end_turn") is not True or _exchange(final) != exchange):
        return None, (), None, ()

    requests = set()
    outcomes = []
    unexpected = []
    for index, message in enumerate(messages):
        role = _role(message)
        if (require_complete and role != "tool"
                and (message["author"].get("name") == _NATIVE_TOOL
                     or "invoked_resource" in message["metadata"])):
            # Native replies can have a neutral recipient. Check their
            # explicit response markers before either pass can skip them.
            raise OSError("Unclassified native Chat response")
        recipient = message.get("recipient")
        if recipient in (None, "all"):
            continue
        if role != "assistant":
            if require_complete:
                raise OSError("Unclassified native Chat recipient")
            continue
        if index <= user_index or _exchange(message) != exchange:
            raise OSError("Native tool request is outside the bound Chat turn")
        if recipient == _NATIVE_TOOL:
            requests.add(message["id"])
        else:
            unexpected.append(recipient if isinstance(recipient, str) and recipient else "unknown")
    for index, record in enumerate(messages):
        if _role(record) != "tool":
            continue
        if index <= user_index or _exchange(record) != exchange:
            raise OSError("Native tool record is outside the bound Chat turn")
        author = record["author"].get("name")
        if author != _NATIVE_TOOL:
            unexpected.append(author if isinstance(author, str) and author else "unknown")
            continue
        parent = record["metadata"].get("parent_id")
        if not isinstance(parent, str) or parent not in requests or positions[parent] >= index:
            raise OSError("Native tool response is not bound to a unique request")
        requests.remove(parent)
        outcomes.append(_tool_result(record))
    if requests:
        return None, tuple(unexpected), None, ()
    request = native_request_digest(conversation["conversation_id"], user["id"], exchange)
    return observation(binding, [receipt for receipt, _ in outcomes]), tuple(unexpected), request, outcomes


class ChatConversationReader:
    """D004 collector reader for native records. Off until explicitly selected."""

    def __init__(self, read_conversation, *, app_id, enabled=False, clock=time.time):
        if not isinstance(app_id, str) or not _APP_ID.fullmatch(app_id) or not callable(read_conversation):
            raise ValueError("Explicit Chat app identity and conversation reader required")
        self.read_conversation = read_conversation
        self.app_id = app_id
        self.enabled = enabled is True
        self.clock = clock

    def __call__(self, binding, deadline):
        if not self.enabled or not _remaining(deadline, self.clock):
            return None
        ref = binding["session_ref"]
        if not _qualified_session(ref):
            raise OSError("Invalid Chat conversation ID")
        response = self.read_conversation(ref, deadline)
        if response is None or not _remaining(deadline, self.clock):
            return None
        report, unexpected, request, _ = _inspect_native_turn(
            response, binding, self.app_id, require_complete=True)
        if unexpected:
            raise OSError("Unexpected native tool record in the completed Chat turn")
        return CompleteChatObservation(request, report) if report is not None else None
