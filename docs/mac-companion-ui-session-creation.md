# D004-E1 — Blank ChatGPT session creation smoke test

## Verified UI evidence

On 2026-12-09, the operator ran `python3 -u -m mac_orchestrator.ui_probe` from a local macOS GUI terminal after granting Accessibility permission to the requesting terminal application.

The probe returned:

- `status: ok`
- `chatgpt_process: ChatGPT`
- `frontmost_app: iTerm2` (ChatGPT was not frontmost)
- `window_count: 1`
- File menu item `New Chat` was present.
- Accessibility exposed shortcut key character `N`, but reported modifier value `0`; do not infer or hard-code a keyboard shortcut from this incomplete modifier data.
- The ChatGPT process and menu tree were accessible. The probe did not activate ChatGPT or interact with any menu item.

The safer first implementation therefore clicks the verified semantic menu item through macOS Accessibility rather than guessing a shortcut.

## Implemented one-shot helper

- Module: `mac_orchestrator/ui_create_chat.py`
- Tests: `tests/test_mac_orchestrator_ui_create_chat.py`
- The helper refuses to run from an SSH session; it must execute inside the logged-in GUI user's local Terminal session.
- It requires both `--confirm` and `--chat-mode-confirmed`.
- It activates the ChatGPT process, verifies the File > New Chat menu item is unique and enabled, and clicks that item.
- It does not type, paste, submit, or read a prompt.
- It makes no API call and sends no model request.
- It reports the menu click as `menu_item_clicked`; this is not yet proof that a new conversation ID was assigned or persisted.

## Local smoke-test command

First ensure ChatGPT is visibly in **Chat** mode (not Work/Codex). Then run from the Mac's local Terminal, not SSH:

```bash
python3 -m mac_orchestrator.ui_create_chat --confirm --chat-mode-confirmed
```

Expected structured result includes:
- `status: menu_item_clicked`
- `blank_chat_requested: true`
- `prompt_submitted: false`
- `model_request_sent: false`
- `api_call_made: false`

Observe the ChatGPT UI and confirm that a blank chat appears. If macOS prompts for Accessibility/Automation permission, approve only the intended Terminal/GUI helper in System Settings. Do not disable SIP or grant permissions to an SSH daemon.

## Remaining D004 work

1. Validate this helper in the actual local ChatGPT client.
2. Add safe accessibility inspection of the active mode and composer state.
3. Add prompt preparation and a separate, explicit submit gate; sending the task prompt uses normal Chat quota, but no API tokens or API charges.
4. Connect B's authenticated private inbox to the session creation lifecycle.
5. Bind the newly observed conversation locator to the cloud task ID.
6. Connect the session to A's installed M6 Companion MCP app.
7. Implement cancellation, recovery, and end-to-end evidence.


## 2026-12-09 CI and operator evidence

The operator's local UI probe succeeded after granting Accessibility permission to the local terminal application. It found the ChatGPT process, one window, the File menu, and the New Chat menu item. ChatGPT was not the frontmost application at probe time. The reported shortcut character was `N`, but the modifier value was `0`; therefore the implementation intentionally uses the semantic File > New Chat menu item rather than assuming a key chord.

The first implementation is committed as `a84fefcc4c0f18a240cbe7d69629f0cb5a94003f`.

GitHub Actions run `48342914054` completed successfully:
- Base test suite: 126 collected, 124 passed, 2 optional MCP SDK tests skipped.
- MCP contract suite: 8 passed.
- Both jobs succeeded.

This is CI evidence only. The helper has not yet been run against the user's actual ChatGPT UI. The first local run must be done in the logged-in GUI Terminal, with Chat mode visibly selected, using both explicit confirmation flags. The result `menu_item_clicked` means the accessibility menu action was invoked; the operator must visually verify that a blank chat appeared. No prompt is sent.
