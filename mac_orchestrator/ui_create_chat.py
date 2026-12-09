"""Explicit one-shot creation of a blank ChatGPT chat via the visible macOS UI.

This does not submit a prompt or call a model. It must run in the logged-in GUI
session, not over SSH. The user must confirm Chat mode before the first smoke
test. The operation only activates ChatGPT and clicks File > New Chat.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess


_APPLESCRIPT = r'''
tell application "System Events"
    set matchingProcesses to every application process whose name is "ChatGPT"
    if (count of matchingProcesses) is not 1 then
        return "status=chatgpt_process_not_unique"
    end if

    set p to item 1 of matchingProcesses
    set frontmost of p to true
    delay 0.3

    tell p
        set fileMenuBarItem to first menu bar item of menu bar 1 whose name is "File"
        set fileMenu to menu 1 of fileMenuBarItem
        set newChatItems to every menu item of fileMenu whose name is "New Chat"
        if (count of newChatItems) is not 1 then
            return "status=new_chat_menu_item_not_unique"
        end if
        set newChatItem to item 1 of newChatItems
        if (enabled of newChatItem) is false then
            return "status=new_chat_menu_item_disabled"
        end if
        click newChatItem
    end tell

    delay 0.8
    set activeNow to frontmost of p
    set windowCountNow to count of windows of p
    return "status=menu_item_clicked" & linefeed & "chatgpt_frontmost=" & (activeNow as text) & linefeed & "window_count=" & (windowCountNow as text)
end tell
'''


def create_blank_chat(*, confirmed: bool = False,
                      chat_mode_confirmed: bool = False,
                      timeout: int = 8) -> dict:
    """Create a blank chat only; never enters or submits any prompt."""
    if not confirmed:
        return {"status": "confirmation_required", "model_request_sent": False}
    if not chat_mode_confirmed:
        return {"status": "chat_mode_confirmation_required", "model_request_sent": False}
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return {
            "status": "gui_session_required",
            "error": "Run this helper in a local Terminal window in the logged-in macOS GUI session.",
            "model_request_sent": False,
        }
    if type(timeout) is not int or not 1 <= timeout <= 15:
        return {"status": "invalid_timeout", "model_request_sent": False}
    osascript = shutil.which("osascript")
    if not osascript:
        return {"status": "unavailable", "error": "osascript not found", "model_request_sent": False}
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
        return {"status": "timeout", "model_request_sent": False}
    except OSError:
        return {"status": "unavailable", "error": "Unable to start osascript", "model_request_sent": False}

    if result.returncode != 0:
        message = (result.stderr or "System Events could not operate the ChatGPT UI").strip()
        return {
            "status": "permission_or_ui_error",
            "error": message[:500],
            "model_request_sent": False,
        }
    values = {}
    for line in (result.stdout or "").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            values[key] = value
    if values.get("status") != "menu_item_clicked":
        return {
            "status": values.get("status", "invalid_output"),
            "model_request_sent": False,
        }
    try:
        window_count = int(values.get("window_count", ""))
    except ValueError:
        window_count = None
    return {
        "status": "menu_item_clicked",
        "chatgpt_frontmost": values.get("chatgpt_frontmost") == "true",
        "window_count": window_count,
        "blank_chat_requested": True,
        "prompt_submitted": False,
        "model_request_sent": False,
        "api_call_made": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create a blank ChatGPT chat through the visible macOS UI; no prompt is submitted."
    )
    parser.add_argument("--confirm", action="store_true",
                        help="confirm that creating one blank chat is intended")
    parser.add_argument("--chat-mode-confirmed", action="store_true",
                        help="confirm Chat mode (not Work/Codex) is selected in ChatGPT")
    args = parser.parse_args()
    result = create_blank_chat(
        confirmed=args.confirm,
        chat_mode_confirmed=args.chat_mode_confirmed,
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2), flush=True)
    return 0 if result["status"] == "menu_item_clicked" else 2


if __name__ == "__main__":
    raise SystemExit(main())
