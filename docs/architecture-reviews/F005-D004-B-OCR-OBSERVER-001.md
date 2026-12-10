# F005 Architecture Review — D004 OCR-first Visual Observer

- Task ID: D004-B-OCR-OBSERVER-001
- Attempt: 1
- Base commit: 40ce3893f080435ccd8e7ba7b436ebcbb63517cf
- Candidate commit: pending
- Builder role: implementation author
- Workspace: isolated GitHub candidate tree and hosted CI; no local Mac runtime was available.
- Rule set: AGENTS.md F005 at the base revision.
- Scope: visual observer module, schema, tests, optional dependency declaration and design document.

| F005 dimension | Result | Evidence |
|---|---|---|
| Responsibility separation | passed | Capture, OCR, classification and future interaction are separate responsibilities. Current observer is read-only and never changes task or delivery state. |
| Architecture layering | passed | Provider-neutral Python code imports no AppKit, Quartz, AppleScript, WinRT or X11. MSS and Tesseract are isolated adapters; F003/F002 are not imported. |
| Interface decoupling | passed | ScreenCaptureProvider/OCRProvider protocols, normalized ScreenFrame/OCRWord DTOs, versioned JSON schema, injected providers and mockable subprocess. |
| State/data/process boundaries | passed | F003 remains task authority; F002 remains delivery ledger; no DB writes. Only navigation/composer crops are OCR'd; no screenshot persistence or raw OCR output. |
| Security and independent acceptance | blocked | No independent Evaluator identity/workspace. No Mac Screen Recording runtime test. Optional dependencies not installed. |
| Maintainability / replaceability | passed | Tesseract can be replaced by another OCR provider; MSS capture can be replaced by another capture provider. Fixed argv, no shell, timeouts, output limits, no disk files, allowlisted anchors and stable error codes. |

## Known limitations
- MSS still uses platform-specific capture backends internally; this is isolated behind one provider interface.
- macOS screen capture permission may be required; it has not been granted by this change.
- Current crops assume ChatGPT occupies the primary display with a predictable layout. No click/coordinate action is implemented.
- OCR can produce false positives; both independent anchors are required for ui_candidate, which is not proof of app identity.
- Session ID and Chat/Work mode remain unknown.

## F004
Awaiting fresh black-box and white-box CI on the exact candidate.

## Overall disposition
BLOCKED — not accepted until exact-candidate CI, independent Evaluator review and actual Mac visual smoke test are complete.
