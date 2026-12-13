# F005 Builder Architecture Review — D004 Screenshot-Grounded Centered Composer Crop

- Task ID: D004-B-OCR-CENTER-CROP-001 (engineering tracking label, not a claimed F003 task)
- Attempt: 1, including test-fixture correction and fresh rerun
- Base commit: 50f763a86d141b2274ff0f6c84594896b0c03a5a
- Code candidate: 9e0a99220f675d253614117092d0a7401ea724ad
- Builder role: implementation author and builder-side reviewer; not independent
- Workspace: isolated GitHub source candidate and hosted CI; no Mac capture performed by builder
- Rule set: AGENTS.md F005, blob 3a958c3b3ebbcf2777be1debecce169c5e6fedc5
- Evidence basis: user-supplied screenshot and prior Mac diagnostics
- Scope: composer capture geometry, regression tests, documentation

| F005 dimension | Result | Evidence / limits |
|---|---|---|
| 1. Responsibility separation | passed | MSS provider owns region geometry/capture; OCR provider and visual classifier unchanged. No interaction or task execution added. |
| 2. Architecture layering | passed | Change stays in visual capture adapter. No OS-specific APIs, Core dependency or F003/F002 dependency introduced. |
| 3. Interface decoupling | passed | CaptureResult, ScreenFrame, OCRProvider and schema v2 unchanged; only internal monitor-relative rectangle changes. |
| 4. State/data/process boundaries | passed | Two bounded region captures remain; no screenshot persistence, database, F003/F002/B Registry, session binding, UI action or API. |
| 5. Security and independent acceptance | blocked | Independent Evaluator unavailable; exact-candidate Mac runtime test pending. Manual capture confirmation remains required. |
| 6. Maintainability and replaceability | passed with limitation | Geometry is explicit and regression-tested against the reported 1680x1050 monitor. This is specifically the blank-chat centered layout; active conversation bottom composer requires a separate layout contract and tests. |

## Screenshot evidence

The screenshot shows a ChatGPT blank-chat welcome screen with the composer centered at approximately 45–49% of display height. It also visibly shows the user-entered text `OCR测试` in the composer. Therefore the previous 78%-height crop missed the field, and the field was not empty. The revised crop is x=40%, y=43%, width=27%, height=10%, chosen to cover the input text area and exclude the model selector.

## F004 exact-candidate evidence

## F004 exact-candidate evidence — centered blank-chat composer crop

Code candidate: `9e0a99220f675d253614117092d0a7401ea724ad`. GitHub Actions run [48522881268](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48522881268), attempt 1, all five jobs succeeded after one test-fixture correction:

- Black-box: 46 passed, 0 failed, 0 skipped.
- White-box: 348 passed, 0 failed, 10 skipped.
- Main suite: 423 tests, 12 skipped (411 passed).
- MCP contract: 14 passed.
- Updater contract: 17 passed.
- Aggregate coverage: 90.09% statements / 81.25% branches.
- `mac_orchestrator/visual_observer.py`: 89.07% statements / 85.19% branches.
- Artifacts: black-box 16391812727, white-box 16393636425, coverage 16392039570.
- Downloaded ZIP SHA-256: black-box `24bb7c5ff9ea7e23d9c8964b34747ac716b11c27cba9a54ddeeb66afd8b5d597`; white-box `5e7828240b5da315f94529360a8d4f56d9527fc488556578bce082fc25bd4b0d`; coverage `16fbb3838bf327bf7ebace3b3c194e4a383b358fbe79d0b1999eba4545456929`.
- Extracted black-box and white-box JSON reports bind to exact candidate `9e0a99220f675d253614117092d0a7401ea724ad`, run 48522881268, attempt 1. Coverage report has all eight required targets and explicit visual observer coverage.
- Initial run 48522648074 had one white-box failure because a legacy synthetic memory-budget test assumed the previous large bottom composer crop. The test was corrected to exercise preflight rejection against the larger navigation crop; production thresholds were not relaxed. Candidate `9e0a9922...` then passed a fresh complete run.


## Disposition

**BLOCKED — builder review and exact-candidate hosted CI pass; independent Evaluator and actual Mac runtime verification remain pending.** No verified composer-empty state, Chat mode, session ID, task/session binding or downstream unlock is claimed.
