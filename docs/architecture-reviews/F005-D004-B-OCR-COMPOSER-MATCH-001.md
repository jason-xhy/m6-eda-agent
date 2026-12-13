# F005 Builder Architecture Review — D004 Composer Placeholder Confidence Tiers

- Task ID: D004-B-OCR-COMPOSER-MATCH-001 (development tracking label, not a claimed F003 task)
- Attempt: 1
- Base commit: ddc34551af24f32e0e84f450e4bfdf60e8341301
- Code candidate: 5874ec4d0d8ad823bc29685ed21d6be278a7604f
- Builder role: implementation author and builder-side reviewer; not independent
- Workspace: GitHub candidate tree, hosted CI and downloaded evidence artifacts; no local Mac runtime used by builder
- Rule set: AGENTS.md F005, blob 3a958c3b3ebbcf2777be1debecce169c5e6fedc5
- Scope: visual observer composer classifier, schema, tests and docs

| F005 dimension | Result | Evidence / limitation |
|---|---|---|
| 1. Responsibility separation | passed | Tesseract provider parses words; pure classifier matches allowlisted whole lines; VisualObserver decides safe visual state; CLI only presents result. No interaction, task lifecycle or message delivery was added. |
| 2. Architecture layering | passed | No OS-specific or vendor-specific API introduced. Composer matching remains in provider-neutral visual observer and has no F003/F002 dependency. |
| 3. Interface decoupling | passed | Versioned schema v2 adds `composer_match_tier` enum; thresholds are explicit constants; matching helper is deterministic and independently testable. No raw OCR text crosses the result interface. |
| 4. State/data/process boundaries | passed | No database writes, F003 task state, B Registry, F002 delivery, session binding, UI actions, screenshots or API calls. Raw OCR words are transient and discarded after classification. |
| 5. Security and independent acceptance | blocked | Independent Evaluator identity/workspace is unavailable. Real Mac run of this exact candidate is pending. The 50-64 tier is diagnostic only and cannot mark composer visible or authorize action. |
| 6. Maintainability and replaceability | passed | Exact normalized full-line allowlist, line grouping, Unicode normalization, punctuation removal, confidence tiers, tests for false positives and line crossing. OCR engine remains replaceable behind OCRProvider. |

## F004 exact-candidate evidence — v2 candidate 36032682fb8e65647a19180ae449eb3e041c70c9

## F004 exact-candidate evidence — composer matching

Code candidate: `5874ec4d0d8ad823bc29685ed21d6be278a7604f`. GitHub Actions run [48518626739](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48518626739), attempt 1:

- Black-box: 46 passed, 0 failed, 0 skipped.
- White-box: 346 passed, 0 failed, 10 skipped.
- Main suite: 421 tests, 12 skipped (409 passed).
- MCP contract: 14 passed.
- Updater contract: 17 passed.
- Aggregate coverage across the eight explicit targets: 90.09% statements / 81.25% branches.
- `mac_orchestrator/visual_observer.py`: 88.05% statements / 85.19% branches.
- Artifacts: black-box 16390972459, white-box suite 16390348737, coverage 16391483398.
- Downloaded ZIP SHA-256: black-box `cd463a322aa9f29fda5566780ef635d0b5a91b54f8f41eb1be7a5599d8b2c4f4`; white-box `311c2c0d5398b6a5e291e6ec70e20a51634106df024d3c7d18098517ff298da2`; coverage `acfaca475c44b3dbd41f367b7f712ef72cb52d194c8dc33153cf2382b1c2f659`. Evidence JSONs were extracted and confirm candidate `5874ec4d0d8ad823bc29685ed21d6be278a7604f`, run 48518626739, attempt 1. Coverage JSON confirms visual observer is included in the eight explicit targets.
- Failed first run 48518420604 exposed a missing test import (`COMPOSER_PLACEHOLDERS`); fixed in `5874ec4d0d8ad823bc29685ed21d6be278a7604f` and rerun from a fresh commit. No failed evidence was reused.


## Disposition

**BLOCKED — builder-side review and exact-candidate v2 hosted CI pass; independent Evaluator and actual Mac runtime verification of v2 are pending.** No composer state is declared verified unless exact allowlisted full-line match is >=65. The v2 contract bump passed fresh CI run 48519465790. No UI action, prompt send, session binding or downstream task unlock is authorized.


## F004 exact-candidate evidence — observation schema v2

Exact candidate: `36032682fb8e65647a19180ae449eb3e041c70c9`. GitHub Actions run [48519465790](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48519465790), attempt 1, all five jobs succeeded:

- Black-box: 46 passed, 0 failed, 0 skipped.
- White-box: 346 passed, 0 failed, 10 skipped.
- Main suite: 421 tests, 12 skipped (409 passed).
- MCP contract: 14 passed.
- Updater contract: 17 passed.
- Aggregate coverage over eight explicit runtime targets: 90.09% statements / 81.25% branches.
- `mac_orchestrator/visual_observer.py`: 89.07% statements / 85.19% branches.
- Artifacts: black-box 16388809552; white-box 16390699951; coverage 16391129847.
- Downloaded ZIP SHA-256: black-box `a809d967e3792c68a99a2ca121f4f6735dc63118240d95dfd402a9e59da3426d`; white-box `8ad74908974dc0409c794b0ac8f62d76d907935c29b1001525c0f9b582cb5d03`; coverage `ba7e42eedc764d7cf1ae3dc0b34659c5d22336ee2eff6651b8a58f5fdaf1f2b1`.
- Extracted black-box and white-box evidence JSONs bind to candidate `36032682fb8e65647a19180ae449eb3e041c70c9`, run 48519465790, attempt 1. Coverage JSON includes the visual observer in the explicit target set; the workflow coverage gate passed.
