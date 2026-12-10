"""Read-only, privacy-bounded macOS Accessibility probe for ChatGPT.

This adapter reads process/window/menu metadata only. It never activates a
window, clicks a control, types, pastes, reads conversation content, or sends.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess


# Keep the script fixed and deliberately narrow. In particular, do not collect
# arbitrary menu item titles: macOS menus may contain account/person names.
_APPLESCRIPT = r'''
tell application "System Events"
    set chatProcesses to every application process whose name is "ChatGPT"
    set processCount to count of chatProcesses
    if processCount is 0 then
        return "status=not_running"
    end if
    if processCount is not 1 then
        return "status=ambiguous_process"
    end if

    set p to item 1 of chatProcesses
    set linesOut to {"status=ok", "chatgpt_process_present=true", "chatgpt_frontmost=" & (frontmost of p as text)}

    try
        set end of linesOut to "window_count=" & ((count of windows of p) as text)
    on error
        set end of linesOut to "window_count=unavailable"
    end try

    try
        repeat with mb in menu bar items of menu bar 1 of p
            set menuName to name of mb
            if menuName is not missing value then
                set end of linesOut to "menu=" & menuName
            end if
            if menuName is "File" then
                try
                    repeat with mi in menu items of menu 1 of mb
                        set itemName to name of mi
                        if itemName is not missing value and itemName is "New Chat" then
                            set end of linesOut to "new_chat_available=true"
                        end if
                    end repeat
                on error
                    return "status=accessibility_error"
                end try
            end if
        end repeat
    on error
        return "status=accessibility_error"
    end try

    set hasFileMenu to false
    set hasNewChat to false
    repeat with lineValue in linesOut
        if lineValue as text is "menu=File" then set hasFileMenu to true
        if lineValue as text is "new_chat_available=true" then set hasNewChat to true
    end repeat
    if hasFileMenu and hasNewChat then
        set end of linesOut to "new_chat_available=true"
    else if hasFileMenu then
        set end of linesOut to "new_chat_available=false"
    else
        set end of linesOut to "new_chat_available=unknown"
    end if
    set end of linesOut to "chat_mode=unknown"

    set oldDelimiters to AppleScript's text item delimiters
    set AppleScript's text item delimiters to linefeed
    set resultText to linesOut as text
    set AppleScript's text item delimiters to oldDelimiters
    return resultText
end tell
'''

SCHEMA_VERSION = "1"

_ALLOWED_STATUS = {
    "ok", "not_running", "ambiguous_process", "accessibility_error",
}
_MAX_OUTPUT_CHARS = 4096
_MAX_LINES = 64


def parse_probe_output(output: str) -> dict:
    """Parse a bounded allowlist of safe UI metadata; discard unknown fields."""
    result = {
        "schema_version": SCHEMA_VERSION,
        "status": "unknown",
        "chatgpt_process_present": False,
        "chatgpt_frontmost": None,
        "window_count": None,
        "menus": [],
        "new_chat_available": None,
        "chat_mode": "unknown",
    }
    if not isinstance(output, str) or len(output) > _MAX_OUTPUT_CHARS:
        return {"schema_version": SCHEMA_VERSION, "status": "invalid_output", "error_code": "OUTPUT_LIMIT"}
    lines = output.splitlines()
    if len(lines) > _MAX_LINES or any(len(line) > 128 for line in lines):
        return {"schema_version": SCHEMA_VERSION, "status": "invalid_output", "error_code": "OUTPUT_LIMIT"}

    for line in lines:
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if key == "status":
            result["status"] = value if value in _ALLOWED_STATUS else "invalid_output"
        elif key == "chatgpt_process_present":
            if value in {"true", "false"}:
                result["chatgpt_process_present"] = value == "true"
            else:
                return {"schema_version": SCHEMA_VERSION, "status": "invalid_output", "error_code": "INVALID_BOOLEAN"}
        elif key == "chatgpt_frontmost":
            if value in {"true", "false"}:
                result["chatgpt_frontmost"] = value == "true"
            else:
                return {"schema_version": SCHEMA_VERSION, "status": "invalid_output", "error_code": "INVALID_BOOLEAN"}
        elif key == "window_count":
            if value == "unavailable":
                result["window_count"] = None
            else:
                try:
                    count = int(value)
                except ValueError:
                    return {"schema_version": SCHEMA_VERSION, "status": "invalid_output", "error_code": "INVALID_WINDOW_COUNT"}
                if not 0 <= count <= 64:
                    return {"schema_version": SCHEMA_VERSION, "status": "invalid_output", "error_code": "INVALID_WINDOW_COUNT"}
                result["window_count"] = count
        elif key == "menu":
            if len(value) <= 32 and value not in result["menus"]:
                result["menus"].append(value)
        elif key == "new_chat_available":
            if value not in {"true", "false", "unknown"}:
                return {"schema_version": SCHEMA_VERSION, "status": "invalid_output", "error_code": "INVALID_NEW_CHAT_STATE"}
            result["new_chat_available"] = {
                "true": True, "false": False, "unknown": None,
            }[value]
        elif key == "chat_mode":
            # This probe intentionally does not infer Chat vs Work/Codex.
            result["chat_mode"] = "unknown"

    if result["status"] == "ok":
        if (not result["chatgpt_process_present"]
                or result["chatgpt_frontmost"] is None
                or result["window_count"] is None
                or "File" not in result["menus"]
                or result["new_chat_available"] is not True):
            result["status"] = "partial"
    if result["status"] == "unknown":
        result["status"] = "invalid_output"
    return result


def probe_chatgpt_ui(*, timeout: int = 8) -> dict:
    """Inspect ChatGPT's process/window/menu metadata without UI interaction."""
    if type(timeout) is not int or not 1 <= timeout <= 30:
        return {"schema_version": SCHEMA_VERSION, "status": "invalid_request", "error_code": "INVALID_TIMEOUT"}
    osascript = shutil.which("osascript")
    if not osascript:
        return {"schema_version": SCHEMA_VERSION, "status": "unavailable", "error_code": "OSASCRIPT_NOT_FOUND"}
    try:
        completed = subprocess.run(
            [osascript, "-e", _APPLESCRIPT],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            shell=False,
            cwd="/",
            env={k: os.environ[k] for k in ("PATH", "HOME", "LANG", "LC_ALL") if k in os.environ},
        )
    except subprocess.TimeoutExpired:
        return {"schema_version": SCHEMA_VERSION, "status": "timeout", "error_code": "AX_TIMEOUT"}
    except OSError:
        return {"schema_version": SCHEMA_VERSION, "status": "unavailable", "error_code": "OSASCRIPT_LAUNCH_FAILED"}
    if completed.returncode != 0:
        # Never echo AppleScript stderr: it may contain private UI details.
        return {"schema_version": SCHEMA_VERSION, "status": "accessibility_error", "error_code": "AX_INSPECTION_FAILED"}
    return parse_probe_output(completed.stdout or "")


def main() -> int:
    result = probe_chatgpt_ui()
    result["ssh_session"] = bool(os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"))
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2), flush=True)
    return 0 if result["status"] == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
