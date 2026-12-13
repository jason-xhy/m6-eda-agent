"""Read-only ChatGPT UI session observer and safe public-AXURL locator.

The adapter never reads composer text, conversation history, window titles,
browser storage, cookies, or app-private data. It only reads process/window
metadata, AXRole counts, and AXURL from one AXWebArea. Raw URLs are parsed in
memory and never returned or logged; only a validated /c/<UUID> locator is
returned to an in-process caller. CLI output redacts that locator.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit


SCHEMA_VERSION = "2"
_OSASCRIPT = Path("/usr/bin/osascript")
_MAX_OUTPUT = 2048
_MAX_ELEMENTS = 512
_CHATGPT_HOSTS = {"chatgpt.com", "chat.openai.com"}
_CONVERSATION_PATH = re.compile(
    r"^/c/([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})/?$"
)

_APPLESCRIPT = r'''
tell application "System Events"
    set matchingProcesses to every application process whose name is "ChatGPT"
    if (count of matchingProcesses) is 0 then return "status=not_running"
    if (count of matchingProcesses) is not 1 then return "status=ambiguous_process"

    set p to item 1 of matchingProcesses
    set windowCount to count of windows of p
    if windowCount is 0 then return "status=no_window"
    if windowCount is not 1 then return "status=ambiguous_window"

    set frontmostFlag to frontmost of p
    try
        set uiElements to entire contents of window 1 of p
        set elementCount to count of uiElements
        if elementCount > 512 then return "status=tree_too_large"
        set textAreaCount to 0
        set webAreaCount to 0
        set webAreaURLCount to 0
        set webAreaURL to ""
        repeat with uiElement in uiElements
            try
                set roleName to value of attribute "AXRole" of uiElement
                if roleName is "AXTextArea" then
                    set textAreaCount to textAreaCount + 1
                else if roleName is "AXWebArea" then
                    set webAreaCount to webAreaCount + 1
                    try
                        set urlValue to value of attribute "AXURL" of uiElement
                        if urlValue is not missing value then
                            set webAreaURLCount to webAreaURLCount + 1
                            set webAreaURL to urlValue as text
                        end if
                    end try
                end if
            end try
        end repeat
    on error
        return "status=accessibility_error"
    end try

    if webAreaCount is 0 then return "status=no_web_area"
    if webAreaCount is not 1 then return "status=ambiguous_web_area"
    if webAreaURLCount is 0 then return "status=url_unavailable"
    if webAreaURLCount is not 1 then return "status=ambiguous_url"

    return "status=ok" & linefeed & ¬
        "chatgpt_frontmost=" & (frontmostFlag as text) & linefeed & ¬
        "window_count=" & (windowCount as text) & linefeed & ¬
        "accessibility_element_count=" & (elementCount as text) & linefeed & ¬
        "text_area_count=" & (textAreaCount as text) & linefeed & ¬
        "web_area_count=" & (webAreaCount as text) & linefeed & ¬
        "web_area_url=" & webAreaURL
end tell
'''


def _local_gui_session() -> bool:
    if (sys.platform != "darwin" or os.getuid() == 0
            or os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY")):
        return False
    try:
        return os.stat("/dev/console").st_uid == os.getuid()
    except OSError:
        return False


def _base_result(status: str, *, error_code: str | None = None) -> dict:
    result = {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "chatgpt_frontmost": None,
        "window_count": None,
        "accessibility_element_count": None,
        "text_area_count": None,
        "text_entry_candidate_state": "unknown",
        "composer_empty": "unverified",
        "chat_mode": "unknown",
        "session_locator_state": "unavailable",
        "session_ref": None,
        "session_ref_verified": False,
        "prompt_submitted": False,
        "api_call_made": False,
        "ui_action_performed": False,
    }
    if error_code:
        result["error_code"] = error_code
    return result


def _extract_session_ref(raw_url: str) -> tuple[str | None, str]:
    """Accept only HTTPS ChatGPT conversation paths; never return the raw URL."""
    if not isinstance(raw_url, str) or not raw_url or len(raw_url) > 1536:
        return None, "untrusted_url"
    try:
        parts = urlsplit(raw_url)
        hostname = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return None, "untrusted_url"
    if (parts.scheme != "https" or hostname not in _CHATGPT_HOSTS
            or parts.username is not None or parts.password is not None
            or port is not None):
        return None, "untrusted_url"
    match = _CONVERSATION_PATH.fullmatch(parts.path)
    if match:
        return match.group(1).lower(), "verified_ax_url"
    if parts.path in {"", "/"}:
        return None, "not_assigned"
    return None, "unsupported_path"


def parse_observation(stdout: str) -> dict:
    """Parse fixed metadata and one AXURL; discard raw URL after validation."""
    if not isinstance(stdout, str) or len(stdout) > _MAX_OUTPUT:
        return _base_result("invalid_output", error_code="OUTPUT_LIMIT")
    values = {}
    allowed = {
        "status", "chatgpt_frontmost", "window_count",
        "accessibility_element_count", "text_area_count",
        "web_area_count", "web_area_url",
    }
    lines = stdout.splitlines()
    if len(lines) > 8 or any(len(line) > 1600 for line in lines):
        return _base_result("invalid_output", error_code="OUTPUT_LIMIT")
    for line in lines:
        key, separator, value = line.partition("=")
        if not separator or key not in allowed or key in values:
            return _base_result("invalid_output", error_code="INVALID_FIELD")
        values[key] = value.strip()

    status = values.get("status")
    terminal_statuses = {
        "not_running", "ambiguous_process", "no_window", "ambiguous_window",
        "tree_too_large", "accessibility_error", "no_web_area",
        "ambiguous_web_area", "url_unavailable", "ambiguous_url",
    }
    if status in terminal_statuses:
        if set(values) != {"status"}:
            return _base_result("invalid_output", error_code="INVALID_FIELD")
        return _base_result(status)
    if status != "ok" or set(values) != allowed:
        return _base_result("invalid_output", error_code="INVALID_FIELD")

    if values["chatgpt_frontmost"] not in {"true", "false"}:
        return _base_result("invalid_output", error_code="INVALID_BOOLEAN")
    parsed = {}
    for field, maximum in (
        ("window_count", 64),
        ("accessibility_element_count", _MAX_ELEMENTS),
        ("text_area_count", _MAX_ELEMENTS),
        ("web_area_count", 8),
    ):
        raw = values[field]
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 3:
            return _base_result("invalid_output", error_code="INVALID_COUNT")
        number = int(raw)
        if number > maximum:
            return _base_result("invalid_output", error_code="INVALID_COUNT")
        parsed[field] = number
    if parsed["window_count"] != 1 or parsed["web_area_count"] != 1:
        return _base_result("invalid_output", error_code="INVALID_COUNT")

    session_ref, locator_state = _extract_session_ref(values["web_area_url"])
    result = _base_result("ok")
    result["chatgpt_frontmost"] = values["chatgpt_frontmost"] == "true"
    result.update(parsed)
    if parsed["text_area_count"] == 0:
        result["text_entry_candidate_state"] = "no_text_area"
    elif parsed["text_area_count"] == 1:
        result["text_entry_candidate_state"] = "single_text_area_candidate"
    else:
        result["text_entry_candidate_state"] = "multiple_text_area_candidates"
    result["session_locator_state"] = locator_state
    result["session_ref"] = session_ref
    result["session_ref_verified"] = session_ref is not None
    return result


def observe_chatgpt_session(*, timeout: int = 8) -> dict:
    """Observe one ChatGPT window and, if exposed, validate its public AXURL."""
    if not _local_gui_session():
        return _base_result("gui_session_required", error_code="LOCAL_GUI_REQUIRED")
    if type(timeout) is not int or not 1 <= timeout <= 15:
        return _base_result("invalid_request", error_code="INVALID_TIMEOUT")
    if not _OSASCRIPT.is_file() or not os.access(_OSASCRIPT, os.X_OK):
        return _base_result("unavailable", error_code="OSASCRIPT_NOT_AVAILABLE")
    try:
        completed = subprocess.run(
            [str(_OSASCRIPT), "-e", _APPLESCRIPT],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            shell=False,
            cwd="/",
            env={key: os.environ[key] for key in ("HOME", "LANG", "LC_ALL") if key in os.environ},
        )
    except subprocess.TimeoutExpired:
        return _base_result("timeout", error_code="AX_TIMEOUT")
    except OSError:
        return _base_result("unavailable", error_code="OSASCRIPT_LAUNCH_FAILED")
    except UnicodeError:
        return _base_result("invalid_output", error_code="INVALID_ENCODING")
    if completed.returncode != 0:
        return _base_result("accessibility_error", error_code="AX_INSPECTION_FAILED")
    return parse_observation(completed.stdout or "")


def main() -> int:
    result = observe_chatgpt_session()
    public_result = dict(result)
    session_ref = public_result.pop("session_ref", None)
    public_result["session_ref_present"] = session_ref is not None
    public_result["ssh_session"] = bool(os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"))
    print(json.dumps(public_result, ensure_ascii=False, sort_keys=True, indent=2), flush=True)
    return 0 if result["status"] == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
