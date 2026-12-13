# F005 Architecture Review — D004 OCR-first Visual Observer

- Task ID: D004-B-OCR-OBSERVER-001
- Attempt: 1
- Base commit: 40ce3893f080435ccd8e7ba7b436ebcbb63517cf
- Candidate commit: 8eb3f82dadceaf3b75439606a73a7811890a404d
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
| Security and independent acceptance | blocked | No independent Evaluator identity/workspace. No Mac Screen Recording runtime test. Optional dependencies not installed. No UI actions or task-state writes are implemented. |
| Maintainability / replaceability | passed | Tesseract can be replaced by another OCR provider; MSS capture can be replaced by another capture provider. Fixed argv, no shell, timeouts, output limits, no disk files, allowlisted anchors and stable error codes. |

## Known limitations
- MSS still uses platform-specific capture backends internally; this is isolated behind one provider interface.
- macOS screen capture permission may be required; it has not been granted by this change.
- Current crops assume ChatGPT occupies the primary display with a predictable layout. No click/coordinate action is implemented.
- OCR can produce false positives; both independent anchors are required for ui_candidate, which is not proof of app identity.
- Session ID and Chat/Work mode remain unknown.

## F004 exact-candidate evidence

GitHub Actions run [48493228913](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48493228913) succeeded on exact candidate `8eb3f82dadceaf3b75439606a73a7811890a404d`:

- Black-box: 43 passed, 0 failed, 0 skipped.
- White-box: 324 passed, 0 failed, 10 skipped.
- Main suite: 399 tests, 12 skipped, no failures.
- MCP contract: 14 passed.
- Updater contract: 17 passed.
- Aggregate coverage: 88.81% statements, 79.25% branches.
- New `mac_orchestrator/visual_observer.py`: 77.34% statements, 66.67% branches; per-file floor 65%/45% passed.
- Artifact IDs: black-box 16375676319; white-box 16374344321; coverage 16375871126.
- Downloaded ZIP SHA-256: black-box `2fca4fb2fbdbf75ea1dce0f3492204044865badece51657574e81b0a043379d9`; white-box `0f0987057254788834b7bc99618a8649869e583e82db0250473419e1be1b30a2`; coverage `5770deb23affbcafafb0cf1526a5229ce82f5d200f160c8b6ddc753ae0268b03`.
- White-box discovery now explicitly includes `test_mac_orchestrator*.py`; coverage target explicitly includes the new visual observer. The exact report was downloaded and checked to confirm both evidence JSONs bind to this candidate.

Earlier attempts retained as failures, not reused: run 48492064835 found an unbounded direct TSV parser test path (fixed with an early output-size check); run 48492254797 passed the suites but did not yet include the visual adapter in the F004 coverage targets; run 48492788780 exposed the missing coverage-target wiring; run 48493051814 exposed a nested TestSuite flattening bug in the new discovery assertion. These were corrected before the final run above.

## Overall disposition
BLOCKED — not accepted until exact-candidate CI, independent Evaluator review and actual Mac visual smoke test are complete.
