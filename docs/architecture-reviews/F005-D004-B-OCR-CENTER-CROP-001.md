# F005 Builder Architecture Review — D004 Centered Blank-Chat Composer Crop

- Task ID: D004-B-OCR-CENTER-CROP-001 (engineering tracking label, not a claimed F003 task)
- Attempt: 1
- Base commit: 50f763a86d141b2274ff0f6c84594896b0c03a5a
- Candidate commit: pending
- Builder role: implementation author and builder-side reviewer; not independent
- Workspace: isolated GitHub source candidate and hosted CI; no Mac capture performed by builder
- Rule set: AGENTS.md F005, blob 3a958c3b3ebbcf2777be1debecce169c5e6fedc5
- Evidence basis: user-provided screenshot and actual prior OCR diagnostics
- Scope: composer region geometry, focused tests and D004 documentation

| F005 dimension | Result | Evidence / limits |
|---|---|---|
| 1. Responsibility separation | passed | MSS provider only defines capture rectangles; OCR provider and visual classifier unchanged. |
| 2. Architecture layering | passed | Change stays in visual capture adapter; no OS-specific APIs or F003/F002 dependency. |
| 3. Interface decoupling | passed | ScreenFrame/CaptureResult and versioned v2 output unchanged; geometry is a provider implementation detail. |
| 4. State/data/process boundaries | passed | Only one bounded composer rectangle changed; no database, task state, delivery, session, UI action, screenshot persistence or API. |
| 5. Security and independent acceptance | blocked | Independent Evaluator unavailable; real Mac validation of the corrected crop is pending. Capture still requires explicit operator confirmation. |
| 6. Maintainability and replaceability | passed with limitation | Geometry is tested against observed 1680x1050 display. This crop targets blank-chat landing layout only; active-chat bottom composer needs a separately reviewed layout. |

## Evidence and limitation

The screenshot shows the blank-chat composer centered around 45–49% of screen height and typed text `OCR测试`. The previous y=78% crop missed the composer. The new region x=40%, y=43%, width=27%, height=10% excludes the right-side model picker. Screenshot dimensions and scaling were derived from the supplied image and user-reported monitor geometry; the code uses monitor-relative percentages. This is a builder-side review only.

## Disposition

BLOCKED — exact-candidate F004, independent Evaluator and actual Mac runtime verification pending. No composer state, session ID, task/session binding or downstream capability is accepted.
