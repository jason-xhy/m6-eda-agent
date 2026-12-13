# F005 Builder review — D004 regional capture privacy correction

Task ID: D004-B-OCR-REGIONAL-001 (development tracking label; not a claimed F003 task)
Attempt: 1, including failed test fixture and correction
Base: ccd037f9be8ee0858b2f513ed71b9f8f6802b6d2
Candidate: e3c4064d67ff4844e0c420d965942242df171164
Role: Builder-side review, same author; no independent Evaluator identity
Workspace: isolated GitHub candidate tree and hosted CI; ZIP inspection in a separate analysis container, not an independent Evaluator workspace. Container cannot resolve GitHub for clone. No Mac runtime access.
Rules: AGENTS.md F005, blob 3a958c3b3ebbcf2777be1debecce169c5e6fedc5.
Observed review time: 2026-12-10 after 08:39 UTC CI completion.

| Dimension | Builder finding | Evidence |
|---|---|---|
| Responsibility separation | passed | In visual_observer.py, MSSCaptureProvider handles geometry and acquisition; VisualObserver consumes provider DTOs; TesseractOCRProvider and classifier unchanged. No scheduler or UI action added. |
| Layering | passed | Adapter remains under mac_orchestrator; no new Core imports or F003/F002/EDA dependencies. Imports of optional MSS remain inside the provider. |
| Interface decoupling | passed | Existing ScreenFrame and provider protocols preserved; explicit CLI confirmation and two new stable error codes documented in schema. Tests inject capture backend, no OS-specific private APIs. |
| State/data/process isolation | passed for candidate boundary | No databases, delivery, UI actions, disk screenshots or network OCR. Two separate bounded rectangles, validated before capture, pixel-size/byte-size checks before RGB conversion. Underlying OS capture implementation is not attested. |
| Security and independent acceptance | blocked | Independent evaluator unavailable; no actual Mac capture, no trusted target-app/window proof. Confirmation only gates CLI, not direct library imports. Future service integration requires trusted local authorization. |
| Maintainability and replaceability | passed with recorded limitations | Negative monitor coordinates, small/oversized screens, pixel mismatch, 2x scale, malformed RGB, errors, unconfirmed and SSH paths tested. Fixed regions on monitor index 1 can contain unrelated visible content, and sequential capture is not atomic. Legacy crop_rgb helper retained for compatibility but not used by MSS adapter. |

No downstream session binding, prompt dispatch, permissions, installation, or activation is unlocked. The next eligible evidence collection is a separately operator-confirmed, one-shot local observation on a non-sensitive blank test chat; no UI actions. If the visual check is ambiguous, remain blocked. No full-window privacy guarantee. The independent F005 machine gate remains a separate unfinished project requirement.

## F004 evidence — regional capture correction

Exact source candidate: `e3c4064d67ff4844e0c420d965942242df171164`; baseline `ccd037f9be8ee0858b2f513ed71b9f8f6802b6d2`. Initial CI 48506435754 on 71da192b failed the synthetic memory-budget assertion because even the largest allowed logical rectangle was below 32 MiB. The test fixture was corrected to make only the second rectangle exceed a synthetic budget. Production limits and existing coverage gates were not weakened.

Run [48506563334](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48506563334), attempt 1, all five jobs passed. Black-box 45 passed/0 skipped; white-box 331 passed/10 skipped; main suite 406 tests/12 skipped (394 passed); MCP 14 passed; updater 17 passed. Aggregate statement/branch coverage 90.28%/80.59%; visual observer 90.23%/80.77% (194/215 statements, 63/78 branches).

Downloaded and checked ZIP SHA-256 against job logs; parsed both report JSONs, which bind the candidate and run above. Artifact evidence:

| Artifact ID | ZIP SHA-256 | JSON SHA-256 |
|---|---|---|
| 16384416009 | 53e98585f493c3fc8ad114757b2b8ab747e0acc6b0eefcbedd7d2c1ac72bd5f2 | 70e7d440b3334b270bda0dbac46781419726a7dadf22c60fb0bae6d0bf1ff7c7 |
| 16384960756 | abdc2d03fbc211d7585ce42330def8358145e8dd539108d9b8439c71c874bb0a | 2c1e67a9cd2881bca6589fb82fd6fc41b85cbaa2922575615ab7b1d9cf51db6d |
| 16384585692 | 1e289a2b8e7f92c84c3ae9935a107eb352cccefdce15286f91663f8dac1d663f | 08c6ce4212b92b772c2d103580e3d2e6dd0b3efebd69c8ba4787e2fd63b3f437 |

