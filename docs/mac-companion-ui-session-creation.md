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

## 2026-12-10 — Hardened one-shot smoke entry point

The operator's earlier read-only Accessibility probe is still evidence of
menu discovery, not of an actual blank chat creation. The updated helper
requires both explicit boolean confirmations, a non-root local macOS
console owner, one ChatGPT process/window, and a unique enabled File >
New Chat menu item. It invokes only the fixed /usr/bin/osascript executable
and never enters text, submits a message, or uses model APIs.

The output contract now reports schema_version=1 and blank_chat_effect:
not_started (definite pre-click refusal), requested (menu action returned
with a single foreground window), or unknown (timeout, process error,
invalid output, or failed postcondition). Raw stderr and arbitrary output
fields are not emitted. A requested action is not proof of a blank
composer, a stable session locator or verified message delivery.
session_ref_verified and automatic_replay are always false. Do not
automatically repeat an uncertain action; visually reconcile first.

Use an isolated checkout of the reviewed candidate in the logged-in
Mac GUI Terminal, with Chat mode visibly selected, to run the same two
confirmation flags. No pilot restart, database access or launchd changes
are required. Stop after one invocation and record the bounded JSON and
whether a blank Chat composer actually appeared. A permission refusal is
a blocker, not grounds for expanding OS permissions automatically.

F004 local preflight: 13 unit tests and 2 external CLI tests passed on
Python 3.13.5 in an isolated Linux workspace; all four Python source/test
blobs were compared to the tested local Git blob hashes. The external
CLI tests only verify refusal, and subprocess/UI outcomes in the unit
tests are explicit fixtures. AppleScript syntax and behavior require
actual macOS execution. Full hosted CI evidence is separate.

F005 Builder review: the patch stays in the existing UI adapter boundary
and its tests. It adds no dependency, cross-layer imports, state store,
network interface, installation, live sender, or authorization for model
calls. Operator confirmation and execution observations remain distinct.
No independent Evaluator acceptance or Mac smoke result is claimed.

## 2026-12-10 — D004 operator-confirmed blank Chat and read-only session observer

- Operator ran candidate `5a67e751e7651b280f1f639d8bcba024cdaf6a6a` in a detached clean worktree on the logged-in Mac GUI session. Actual CLI result: `status=menu_item_clicked`, `blank_chat_effect=requested`, `chatgpt_frontmost=true`, `window_count=1`, `session_ref_verified=false`, `prompt_submitted=false`, `model_request_sent=false`, `api_call_made=false`, `automatic_replay=false`.
- Operator separately confirmed in ChatGPT UI that a new blank chat appeared and the composer was empty. This is human visual confirmation, not a machine-verified session ID and not a task/session binding. No prompt was sent.
- Next adapter is intentionally read-only: it inspects only process/window counts, frontmost boolean and AXRole counts. It does not read AXValue, window title, URL, chat history, composer text, account labels or app storage. A text area is only a candidate control; composer emptiness and Chat mode remain unverified by the adapter. Session reference remains null/unverified.

## 2026-12-10 — Operator visual confirmation and read-only session observation

The operator ran the hardened blank-chat smoke helper from an isolated, clean Mac worktree at commit `5a67e751e7651b280f1f639d8bcba024cdaf6a6a`. The exact output reported `menu_item_clicked`, `blank_chat_effect=requested`, one frontmost ChatGPT window, and `session_ref_verified=false`, `prompt_submitted=false`, `model_request_sent=false`, `api_call_made=false`, `automatic_replay=false`. The operator then confirmed visually that a new blank chat appeared and its composer was empty. This is human visual confirmation only; it does not identify a stable conversation ID or bind a task to that chat.

A separate read-only observer is now available as `python3 -m mac_orchestrator.ui_session_observe`. It reports only frontmost boolean, window count, total Accessibility element count and AXTextArea count. AXTextArea is only a candidate signal; the adapter deliberately does not read composer contents, so `composer_empty` remains `unverified`. It does not inspect Chat mode, session IDs, window titles, URLs, conversation history, browser storage or private app data. It never activates, clicks, types, pastes or submits.

## 2026-12-10 — Safe session locator via public macOS Accessibility URL attribute

Apple documents `NSAccessibilityURLAttribute` as the URL associated with an Accessibility element ([Apple AppKit Accessibility attributes](https://developer.apple.com/documentation/appkit/nsaccessibility-swift.struct/attribute?language=objc)). WebKit's public Accessibility implementation exposes this attribute on WebArea elements ([WebKit Accessibility implementation](https://github.com/WebKit/WebKit/blob/main/Source/WebCore/accessibility/mac/WebAccessibilityObjectWrapperMac.mm)). The D004 observer now reads `AXURL` only from exactly one `AXWebArea` in the single ChatGPT window.

The raw URL is parsed in memory and discarded. A locator is accepted only for HTTPS on `chatgpt.com` or `chat.openai.com` with a canonical `/c/<UUID>` path. Query strings, fragments, credentials, ports, full URLs and raw session IDs are not printed or logged. CLI output reports only whether a locator is present. If the app exposes no WebArea URL, the URL is the blank-chat root, the host/path is unsupported, or multiple WebAreas exist, the observer returns no verified locator; it never guesses one.

The adapter still does not read composer contents, Chat mode, conversation history, window title or private app storage, and it performs no UI action. This code has hosted CI evidence only; the AXURL attribute must still be verified against the actual ChatGPT macOS app before using the locator for task/session binding.
