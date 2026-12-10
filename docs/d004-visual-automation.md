# D004 — Cross-platform OCR-first ChatGPT UI automation

## Decision

Use OCR-first visual observation for the ChatGPT desktop UI. macOS Accessibility/AppleScript is no longer the primary UI state-detection mechanism. It may remain an optional diagnostic adapter, but its absence must not block the provider-neutral visual pipeline.

The design separates four responsibilities:

1. **Screen capture provider** — obtains a display frame and returns bounded in-memory crops.
2. **OCR provider** — converts pixels into word boxes and confidence values. Default is offline Tesseract; other providers can be injected.
3. **Visual state classifier** — matches only an allowlist of UI anchors. It never returns arbitrary OCR text.
4. **Interaction adapter** — a separate future component for clicks/keyboard input. It is not part of the read-only observer and cannot bypass F003/F002 or approval.

F003 remains the only task-lifecycle authority. F002 remains the message-delivery ledger. B owns only session metadata. OCR observations are evidence, not task-state transitions.

## Cross-platform implementation

- Capture: optional Python MSS provider. MSS exposes a common Python interface across macOS, Windows and Linux while using platform-specific capture backends underneath.
- OCR: Tesseract 5 CLI, offline and cross-platform. The executable and trained language data are platform installations; the Python adapter uses fixed argv, stdin/stdout, bounded output and a timeout.
- The Python core depends only on provider protocols and normalized OCR word boxes. It does not import AppKit, Quartz, AppleScript, WinRT or X11.
- Optional dependencies are listed in `requirements-visual.txt`; Tesseract itself is installed separately. The project does not auto-install binaries or request elevated privileges.

References:
- Tesseract 5 manual: https://tesseract-ocr.github.io/tessdoc/
- Tesseract platform installation: https://github.com/tesseract-ocr/tessdoc/blob/main/Installation.md
- MSS capture API/platform backends: https://python-mss.readthedocs.io/latest/usage.html

## Privacy boundary

The observer captures one display frame in memory and OCRs only:
- upper-left navigation strip (top 16%, left 34%) for a New Chat anchor;
- lower composer strip (bottom 22%, center/right area) for a known empty-composer placeholder.

The central message-history region is not sent to OCR. Screenshots are never written to disk, uploaded, logged or returned. OCR words are transient; only allowlisted anchor booleans are exposed. Unknown text is discarded. The observer never returns or stores prompt text, message contents, account names, window titles, browser databases, cookies or app-private storage.

On macOS, screen capture may require Screen Recording permission for the chosen local runner/terminal. The permission is not granted automatically; the user must approve the specific trusted application in macOS Settings. No permission change is performed by this code.

## Current scope and limitations

The first iteration is READ-ONLY. It can report:
- whether the navigation crop contains a high-confidence New Chat anchor;
- whether the composer crop contains a known placeholder;
- a conservative `chatgpt_like` visual signature when both are present.

It deliberately cannot:
- prove Chat vs Work/Codex mode;
- obtain a native-app conversation ID;
- claim a verified task/session binding;
- click, type, paste, submit, send or create chats.

A visible placeholder is a UI signal, not proof of the expected account or mode. Missing or ambiguous anchors return partial/unknown and cannot trigger interaction.

## Next stages

1. Check whether MSS and Tesseract are already present.
2. After review, ask the user to approve Screen Recording for the trusted local runner if macOS requires it.
3. Run a read-only Mac visual smoke test and tune crop geometry using only safe anchor results.
4. Add fixture-based tests across scaling, dark/light themes, languages and window sizes.
5. Add a separate interaction adapter with click confirmation and postcondition checks. UI actions require a separate approval.
6. Keep session ID unverified unless a stable public locator is actually exposed. Ambiguous post-send outcomes remain `unknown`; never automatically replay.

No software was installed in this iteration. If dependencies are missing, propose exact install commands and impact before installing them.


## F004 validation status

The exact candidate `8eb3f82dadceaf3b75439606a73a7811890a404d` passed GitHub Actions run [48493228913](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48493228913): black-box 43 passed; white-box 324 passed / 10 skipped; main suite 399 tests / 12 skipped; MCP 14 passed; updater 17 passed. Aggregate coverage is 88.81% statements / 79.25% branches. The visual observer itself is 77.34% statements / 66.67% branches and is now an explicit F004 coverage target.

This is hosted CI evidence only. The user's Mac has not run the OCR observer yet; MSS/Tesseract availability and macOS Screen Recording permission remain unknown. Independent Evaluator review remains pending.
