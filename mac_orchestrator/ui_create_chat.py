"""Operator-confirmed one-shot blank ChatGPT UI smoke test; never sends text.

The returned observation is evidence about a menu action, not a verified chat
ID or an autonomous sender. Timeout or invalid postconditions forbid replay.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


_OSASCRIPT = Path('/usr/bin/osascript')
_APPLESCRIPT = r'''
tell application "System Events"
    set matchingProcesses to every application process whose name is "ChatGPT"
    if (count of matchingProcesses) is not 1 then
        return "status=chatgpt_process_not_unique"
    end if
    set p to item 1 of matchingProcesses
    if (count of windows of p) is not 1 then
        return "status=window_not_unique"
    end if
    set frontmost of p to true
    delay 0.3
    if (frontmost of p) is false then
        return "status=foreground_unconfirmed"
    end if
    tell p
        if (count of windows) is not 1 then
            return "status=window_not_unique"
        end if
        set fileItems to every menu bar item of menu bar 1 whose name is "File"
        if (count of fileItems) is not 1 then
            return "status=file_menu_not_unique"
        end if
        set fileMenu to menu 1 of item 1 of fileItems
        set newChatItems to every menu item of fileMenu whose name is "New Chat"
        if (count of newChatItems) is not 1 then
            return "status=new_chat_menu_item_not_unique"
        end if
        set newChatItem to item 1 of newChatItems
        if (enabled of newChatItem) is false then
            return "status=new_chat_menu_item_disabled"
        end if
        if (frontmost of p) is false then
            return "status=foreground_unconfirmed"
        end if
        click newChatItem
    end tell
    delay 0.8
    return "status=menu_item_clicked" & linefeed & "chatgpt_frontmost=" & (frontmost of p as text) & linefeed & "window_count=" & ((count of windows of p) as text)
end tell
'''

_NO_CLICK = frozenset(("chatgpt_process_not_unique", "window_not_unique",
                      "foreground_unconfirmed", "file_menu_not_unique",
                      "new_chat_menu_item_not_unique", "new_chat_menu_item_disabled"))


def _result(status: str, effect: str = "not_started", **extra) -> dict:
    return {"schema_version": "1", "status": status, "blank_chat_effect": effect,
            "prompt_submitted": False, "model_request_sent": False, "api_call_made": False,
            "session_ref_verified": False, "automatic_replay": False, **extra}


def _local_gui() -> bool:
    if (sys.platform != "darwin" or os.getuid() == 0
            or os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY")):
        return False
    try:
        return os.stat("/dev/console").st_uid == os.getuid()
    except OSError:
        return False


def _parse_result(stdout: str) -> dict:
    if not isinstance(stdout, str) or len(stdout) > 512:
        return _result("invalid_output", "unknown")
    values = {}
    for line in stdout.splitlines():
        key, sep, value = line.partition("=")
        if (not sep or key in values or key not in
                ("status", "chatgpt_frontmost", "window_count")):
            return _result("invalid_output", "unknown")
        values[key] = value
    status = values.get("status")
    if status in _NO_CLICK and set(values) == {"status"}:
        return _result(status)
    if status != "menu_item_clicked" or set(values) != {"status", "chatgpt_frontmost", "window_count"}:
        return _result("invalid_output", "unknown")
    if values["chatgpt_frontmost"] not in ("true", "false"):
        return _result("invalid_output", "unknown")
    raw_count = values["window_count"]
    if not raw_count.isascii() or not raw_count.isdecimal() or len(raw_count) > 2:
        return _result("invalid_output", "unknown")
    count = int(raw_count)
    if count > 64:
        return _result("invalid_output", "unknown")
    if values["chatgpt_frontmost"] != "true" or count != 1:
        return _result("postcondition_unverified", "unknown", window_count=count,
                       chatgpt_frontmost=values["chatgpt_frontmost"] == "true")
    return _result("menu_item_clicked", "requested", blank_chat_requested=True,
                   window_count=count, chatgpt_frontmost=True)


def create_blank_chat(*, confirmed: bool = False,
                      chat_mode_confirmed: bool = False,
                      timeout: int = 8) -> dict:
    """One local action after explicit operator confirmation of the Chat mode.

    Never infers mode, a stable conversation locator or an empty composer from
    a menu click. The operator must visually confirm the blank chat afterward.
    """
    if confirmed is not True:
        return _result("confirmation_required")
    if chat_mode_confirmed is not True:
        return _result("chat_mode_confirmation_required")
    if not _local_gui():
        return _result("gui_session_required")
    if type(timeout) is not int or not 1 <= timeout <= 15:
        return _result("invalid_timeout")
    if not _OSASCRIPT.is_file() or not os.access(_OSASCRIPT, os.X_OK):
        return _result("unavailable")
    try:
        completed = subprocess.run(
            [str(_OSASCRIPT), "-e", _APPLESCRIPT], capture_output=True, text=True,
            timeout=timeout, check=False, shell=False, cwd="/",
            env={k: os.environ[k] for k in ("HOME", "LANG", "LC_ALL") if k in os.environ},
        )
    except subprocess.TimeoutExpired:
        return _result("timeout", "unknown")
    except OSError:
        return _result("launch_error", "unknown")
    except UnicodeError:
        return _result("invalid_output", "unknown")
    if completed.returncode != 0:
        # A nonzero exit can happen after the click. Never echo raw stderr.
        return _result("permission_or_ui_error", "unknown")
    return _parse_result(completed.stdout)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm", action="store_true",
                        help="confirm one blank chat menu action")
    parser.add_argument("--chat-mode-confirmed", action="store_true",
                        help="operator has visually selected Chat, not Work or Codex")
    args = parser.parse_args()
    result = create_blank_chat(confirmed=args.confirm, chat_mode_confirmed=args.chat_mode_confirmed)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2), flush=True)
    return 0 if result["status"] == "menu_item_clicked" else 2


if __name__ == "__main__":
    raise SystemExit(main())
