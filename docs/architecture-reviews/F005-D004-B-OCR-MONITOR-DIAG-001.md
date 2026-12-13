# F005 Builder Architecture Review — D004 Safe Monitor Selection and OCR Diagnostics

- Task ID: D004-B-OCR-MONITOR-DIAG-001 (development tracking label; not a claimed F003 task)
- Attempt: 1
- Base commit: 169bcd33da0e3bd01492dda57d90707a1c44813e
- Candidate code commit: 35a71ee19ce8c37fdea92eb71a7d2f91f38d6727
- Builder role: implementation author and builder-side reviewer; same identity, not independent.
- Workspace: isolated GitHub candidate tree plus hosted CI and downloaded artifacts; no local Mac screen capture was performed by builder.
- Rule set: `AGENTS.md` F005, blob `3a958c3b3ebbcf2777be1debecce169c5e6fedc5`.
- Scope: `mac_orchestrator/visual_observer.py`, its schema, tests, and D004 documentation.

## Six-dimensional review

| Dimension | Result | Evidence and limits |
|---|---|---|
| 1. Responsibility separation | passed | MSS adapter owns monitor enumeration and region capture; OCR adapter owns TSV conversion; VisualObserver owns allowlisted classification and aggregate diagnostics. No task dispatch, approval, session binding or UI interaction added. |
| 2. Architecture layering | passed | Provider-neutral core uses ScreenCaptureProvider/OCRProvider and DTOs. MSS/Tesseract remain adapters. No AppKit, Accessibility, WinRT, X11, F003, F002, GitHub or model-vendor dependency added to visual core. |
| 3. Interface decoupling | passed | CaptureResult separates frames from safe metadata; CLI options are explicit; schema constrains geometry, word counts, confidence buckets and pixel-activity buckets. OCR implementation remains replaceable. |
| 4. State/data/process boundaries | passed | No SQLite, F003 task state, F002 delivery, B Registry or cross-task mutable state. Exactly two bounded MSS region grabs; no application-level full-monitor capture. Raw pixels and OCR words are transient; no disk screenshot or log. Captures are sequential and can be stale relative to UI movement. |
| 5. Security and independent acceptance | blocked | No independent Evaluator identity/workspace; no real Mac diagnostics run of this candidate; Screen Recording permission status is not proven. Manual `--confirm-capture` is an operator guard, not a trusted service authorization boundary. No automatic OCR across monitors. |
| 6. Maintainability and replaceability | passed with limitations | Explicit monitor selection, monitor inventory, fixed region geometry, safe diagnostics and mockable MSS backend. The fixed crop ratios may miss controls on different scaling/layouts; OCR false negatives remain possible. Pixel activity is only a coarse signal and cannot prove permission state. |

## F004 evidence


## F004 exact-candidate evidence — safe monitor diagnostics

Code candidate: `35a71ee19ce8c37fdea92eb71a7d2f91f38d6727`. GitHub Actions run [48512780700](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48512780700), attempt 1, all five jobs succeeded:

- Black-box: 46 passed, 0 failed, 0 skipped.
- White-box: 338 passed, 0 failed, 10 skipped.
- Main suite: 413 tests, 12 skipped (401 passed).
- MCP contract: 14 passed.
- Updater contract: 17 passed.
- Aggregate coverage: 89.98% statements / 80.94% branches.
- `mac_orchestrator/visual_observer.py`: 88.26% statements / 83.33% branches; explicit coverage target.
- Artifacts and downloaded ZIP SHA-256:
  - black-box `16386428918`: `1208365c464e2c5113dfa9f01f33d30be34fb37276f47c0593f19def635f2ed0`
  - white-box `16387107152`: `f1028a2858a98d887cb31b9de3954e8a8f28739e8ef780f8784622e993c7a506`
  - coverage `16387347051`: `893ce4c129d382ad56904bf6b3cbd4cb1ef028e402c13cbf2756301f71d76060`
- Extracted evidence JSON confirms both suite reports bind to candidate `35a71ee19ce8c37fdea92eb71a7d2f91f38d6727`, run 48512780700, attempt 1; coverage JSON contains all eight required coverage targets and confirms visual observer line/branch counts.

Previous iteration history retained: run 48511998643 failed due to test-fixture integration errors after introducing CaptureResult; fixed in `afd2e41a92057a5d2c491633b14545a554092db1`. That candidate passed run 48512236742 (black-box 46, white-box 337/10 skipped, main 412/12 skipped, aggregate 90.01%/80.95%). The subsequent coarse pixel-activity diagnostic and stricter schema are in final candidate `35a71ee19ce8c37fdea92eb71a7d2f91f38d6727`, with a fresh successful run 48512780700. No old CI result is substituted for final evidence.


## Disposition

**BLOCKED — builder review and exact-candidate CI pass; independent Evaluator and actual Mac runtime diagnostics remain pending.** This does not authorize any UI action, prompt submission, task/session binding, F003/F002 transition, persistent service, or downstream task unlock.
