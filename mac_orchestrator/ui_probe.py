"""Read-only ChatGPT UI capability probe for macOS.

This probe inspects process/menu metadata only. It does not activate windows,
click controls, type, paste, read chat content, or submit messages.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path


_APPLESCRIPT = r'''
tell application "System Events"
    set chatProcesses to every application process whose name contains "ChatGPT"
    set frontmostName to ""
    try
        set frontmostName to name of first application process whose frontmost is true
    end try
    if (count of chatProcesses) is 0 then
        return "status=not_running" & linefeed & "frontmost_app=" & frontmostName
    end if

    set p to item 1 of chatProcesses
    set linesOut to {"status=ok", "chatgpt_process=" & (name of p), "chatgpt_frontmost=" & (frontmost of p as text), "frontmost_app=" & frontmostName}
    try
        set end of linesOut to "window_count=" & ((count of windows of p) as text)
    on error
        set end of linesOut to "window_count=unavailable"
    end try

    try
        repeat with mb in menu bar items of menu bar 1 of p
            set menuName to name of mb
            set end of linesOut to "menu=" & menuName
            try
                repeat with mi in menu items of menu 1 of mb
                    set itemName to name of mi
                    set keyChar to ""
                    set keyMods to ""
                    try
                        set keyChar to value of attribute "AXMenuItemCmdChar" of mi as text
                    end try
                    try
                        set keyMods to value of attribute "AXMenuItemCmdModifiers" of mi as text
                    end try
                    set end of linesOut to "item=" & menuName & "|" & itemName & "|" & keyChar & "|" & keyMods
                end repeat
            end try
        end repeat
    on error errText
        set end of linesOut to "menu_error=" & errText
    end try

    set oldDelimiters to AppleScript's text item delimiters
    set AppleScript's text item delimiters to linefeed
    set resultText to linesOut as text
    set AppleScript's text item delimiters to oldDelimiters
    return resultText
end tell
'''


def parse_probe_output(output: str) -> dict:
    result = {
        "status": "unknown",
        "chatgpt_process": None,
        "chatgpt_frontmost": False,
        "frontmost_app": None,
        "window_count": None,
        "menus": [],
        "items": [],
        "new_chat_candidates": [],
    }
    for line in output.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key == "status":
            result["status"] = value
        elif key == "chatgpt_process":
            result["chatgpt_process"] = value
        elif key == "chatgpt_frontmost":
            result["chatgpt_frontmost"] = value.strip().lower() == "true"
        elif key == "frontmost_app":
            result["frontmost_app"] = value
        elif key == "window_count":
            try:
                result["window_count"] = int(value)
            except ValueError:
                result["window_count"] = None
        elif key == "menu":
            result["menus"].append(value)
        elif key == "item":
            fields = value.split("|", 3)
            if len(fields) == 4:
                item = {
                    "menu": fields[0],
                    "title": fields[1],
                    "shortcut_key": fields[2] or None,
                    "shortcut_modifiers": fields[3] or None,
                }
                result["items"].append(item)
                if "new chat" in fields[1].strip().lower():
                    result["new_chat_candidates"].append(item)
        elif key == "menu_error":
            result["menu_error"] = value[:300]
    return result


def probe_chatgpt_ui(*, timeout: int = 8) -> dict:
    """Inspect the ChatGPT UI without sending input or changing foreground state."""
    osascript = shutil.which("osascript")
    if not osascript:
        return {"status": "unavailable", "error": "osascript not found"}
    try:
        result = subprocess.run(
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
        return {"status": "timeout", "error": "ChatGPT UI probe timed out; check the logged-in GUI session and local permission prompts"}
    except OSError:
        return {"status": "unavailable", "error": "Unable to start osascript"}
    if result.returncode != 0:
        message = (result.stderr or "System Events UI inspection failed").strip()
        home = str(Path.home())
        if home and home != "/":
            message = message.replace(home, "<HOME>")
        return {"status": "permission_or_ui_error", "error": message[:500]}
    data = parse_probe_output(result.stdout or "")
    if data["status"] not in {"ok", "not_running"}:
        return {"status": "invalid_output", "error": "System Events did not return a recognized probe status"}
    if data["status"] == "ok" and (data.get("menu_error") or not data["menus"]):
        data["status"] = "partial"
    return data


def main() -> int:
    result = probe_chatgpt_ui()
    result["ssh_session"] = bool(os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"))
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2), flush=True)
    return 0 if result["status"] == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
