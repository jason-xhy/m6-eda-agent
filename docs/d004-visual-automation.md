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

The observer requests two separate bounded rectangles from MSS and OCRs only:
- upper-left navigation strip (top 16%, left 34%) for a New Chat anchor;
- lower composer strip (bottom 22%, center/right area) for a known empty-composer placeholder.

Application code no longer requests or constructs a full-display image; the capture backend may internally access display buffers. Fixed rectangles do not guarantee the absence of message history or other private material when the layout changes. Use a single operator-approved blank test chat, hide other windows, and do not run against a sensitive display. The two captures are sequential, not an atomic UI snapshot. Screenshots are not written to disk, uploaded, logged or emitted by the CLI. OCR words are transient; only allowlisted anchor booleans are exposed. Unknown text is discarded. The observer never returns or stores prompt text, message contents, account names, window titles, browser databases, cookies or app-private storage.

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

This is hosted CI evidence only. The user's Mac has not run the OCR observer yet. The operator subsequently verified MSS 10.2.0, Tesseract 5.5.5 and eng/chi_sim; Screen Recording permission and actual capture remain unverified. Independent Evaluator review remains pending.

## Regional capture correction (2026-12-10)

The CLI now requires explicit `--confirm-capture` and refuses SSH sessions. `--contract` remains capture-free. The two rectangles are preflighted against monitor geometry and memory bounds before either grab. Only 1x or 2x expected pixel dimensions are accepted. These are fixed experimental regions on monitor index 1; app identity, display selection, layout and privacy must be checked by the operator. OCR anchors are not authorization to interact or proof of a verified session. No background deployment, model invocation or permission changes are included. MSS v10.2.0 reference: https://python-mss.readthedocs.io/v10.2.0/examples.html .

Regional-capture source candidate `e3c4064d67ff4844e0c420d965942242df171164` passed hosted CI 48506563334. See [Builder review and evidence](architecture-reviews/F005-D004-B-OCR-REGIONAL-001.md). Independent evaluation remains blocked; no real capture has been performed. The CLI requires manual `--confirm-capture`; this is not a window-identity or service authorization boundary.


## Monitor selection and safe diagnostics (2026-12-10)

The previous `not_detected` observation did not establish which physical display was selected or whether the fixed rectangles covered the ChatGPT window. The CLI now supports:

- `--list-monitors`: lists physical monitor indices and geometry only; it does not call `grab`.
- `--monitor-index N`: selects one physical monitor (default 1); no automatic OCR scan of other monitors.
- `--diagnostics`: adds monitor geometry, the two requested region rectangles and pixel sizes, OCR word counts and confidence buckets. It never returns OCR text or screenshots.

Example sequence: first run `python -m mac_orchestrator.visual_observer --list-monitors`; choose the display containing the blank test chat; then run with `--confirm-capture --monitor-index N --diagnostics`. The fixed crops are still experimental. If they do not cover the controls, remain `not_detected`; do not widen to the message-history region or log OCR text. The list operation only queries display geometry. A diagnostics capture still requires explicit operator confirmation and may contain content inside the selected rectangles; use only a blank, non-sensitive test screen.


## Safe monitor/OCR diagnostics (2026-12-10)

The CLI provides `--list-monitors` (geometry only, no pixel capture), `--monitor-index N` (one explicitly selected physical display; default 1), and `--diagnostics`. Diagnostics contain only selected monitor and region geometry, OCR word counts, confidence buckets, and a coarse pixel-activity bucket (`near_black`, `sparse`, `moderate`, `dense`). No OCR words, screenshot bytes, or image-derived color values are returned. The pixel bucket helps distinguish an almost-black capture from a populated region, but does not prove Screen Recording authorization or identify the app. It can also be affected by dark themes and blank content.

The first Mac OCR attempt returned `not_detected` without a capture error. That result alone cannot distinguish wrong monitor, crop mismatch, OCR mismatch, or a blank/permission-limited capture. Use `--list-monitors` first, choose the physical display that contains the approved blank ChatGPT test window, then run a single `--diagnostics` capture after checking the trusted terminal's Screen Recording permission. Do not automatically scan every display.

## Mac monitor selection and read-only diagnostics

First list physical displays without requesting pixels:

```bash
export PATH="/opt/local/bin:/opt/local/sbin:$PATH"
"$HOME/.venvs/m6-eda-agent-visual/bin/python" -m mac_orchestrator.visual_observer --list-monitors
```

Choose the monitor index that contains the ChatGPT blank test window. The command reports only monitor index and geometry; it does not call `grab` or run OCR.

Then, only after confirming the selected display shows the approved blank test chat and no sensitive material inside the two fixed regions, run one diagnostic capture:

```bash
"$HOME/.venvs/m6-eda-agent-visual/bin/python" -m mac_orchestrator.visual_observer \
  --confirm-capture --monitor-index N --diagnostics
```

Replace `N` with the selected physical monitor index. Output includes the selected monitor geometry, the two requested rectangle and pixel dimensions, per-region OCR word counts, confidence buckets and coarse pixel-activity buckets. It never emits OCR text or screenshots. `near_black` can indicate a blank/permission-limited capture, but is not proof of a permission failure; dark themes and empty regions also affect this signal. `not_detected` means the allowlisted UI anchors were not found in the selected crops; it does not mean the app is absent.

If the first permission dialog was dismissed or not enabled, check System Settings → Privacy & Security → Screen Recording (wording can vary) and verify the actual terminal app used to run Python is enabled. macOS may not show the prompt again after the first decision. Do not reset TCC permissions or change ownership of system directories. Fully quit/reopen the terminal only if macOS indicates a restart is needed after a permission change.


## Composer placeholder matching refinement (2026-12-10)

The Mac diagnostic showed the navigation anchor was visible and the composer crop contained six OCR words, but no current placeholder phrase matched. The user did not provide the recognized words or screenshot; those remain private.

The classifier now supports a conservative English/Chinese allowlist (including Message, Message ChatGPT, Ask ChatGPT, Ask anything, Send a message, Type a message, 向 ChatGPT 发送消息, 给 ChatGPT 发消息, 发送消息, 向 ChatGPT 提问). Composer matching is whole-line exact after Unicode normalization and punctuation removal; words from separate OCR lines are never joined.

Two thresholds are reported without exposing text:
- `matched_at_65`: exact allowlisted line at confidence >=65; this is the only positive composer placeholder signal.
- `matched_at_50`: exact allowlisted line at confidence >=50 but not >=65; diagnostic only, overall status remains partial and composer emptiness remains unverified.
- `not_matched`: no exact allowlisted line.

Generic substring matches are deliberately rejected. No OCR text or image is logged or returned. A positive visual signature still does not establish Chat mode or session identity and never authorizes interaction.

## Composer placeholder recognition refinement (2026-12-10)

The operator's real Mac result showed the navigation anchor visible and six words in the composer crop (four at confidence 65-84, two below 65), but no existing placeholder matched. The recognized words and screenshot were not shared and are not required.

The allowlist now includes conservative English and Chinese variants: `Message`, `Message ChatGPT`, `Ask ChatGPT`, `Ask anything`, `Send a message`, `Type a message`, `向 ChatGPT 发送消息`, `给 ChatGPT 发消息`, `发送消息`, and `向 ChatGPT 提问`.

Composer detection requires an exact normalized whole-line match; substrings and words across different OCR lines do not match. The output exposes only:
- `matched_at_65`: exact allowlisted line with every selected word at confidence >=65; may set `composer_placeholder=visible`.
- `matched_at_50`: exact line at confidence >=50 but below 65; diagnostic only, remains `partial` and `composer_empty=unverified`.
- `not_matched`: no exact allowlisted line.

No OCR words, images or user-authored content are returned. A visible placeholder is still only visual evidence, not proof of Chat mode, account identity or session binding.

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



## Observation contract version 2

The composer match tier is an externally visible result field. This is a schema change, so the observer contract is versioned as v2 rather than silently extending v1. Consumers must reject unknown versions and must not treat `matched_at_50` as a positive composer signal.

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


## Blank-chat centered composer correction (2026-12-10)

The operator supplied a screenshot of the exact ChatGPT macOS blank-chat landing screen used during the prior OCR attempt. It shows the composer centered horizontally around 45–49% of display height, not docked at the bottom. The composer also contained the operator-entered text `OCR测试`, so it was not an empty composer and the placeholder text was not expected to be visible.

The previous fixed composer crop began at 78% of display height and therefore missed the actual composer entirely; the two OCR words from that lower strip were not valid evidence about the composer. The navigation crop correctly found the New Chat anchor.

The crop is now centered at x=40%, y=43%, width=27%, height=10% of the selected physical display. It is deliberately narrow: it includes the left input-text area, excludes the right-side model picker, and avoids the greeting above. This layout is specifically for the blank-chat landing screen. An active conversation's bottom-docked composer is a separate layout and is not yet supported by this crop. No OCR text or image is logged or returned.

## Screenshot-grounded blank-chat crop correction

The operator supplied a screenshot of the ChatGPT macOS blank-chat landing page. The New Chat navigation anchor was visible. The composer was centered at approximately 45–49% of screen height, while the prior composer crop started at 78% and captured the wrong area. The composer contained operator-entered text `OCR测试`, so placeholder matching was not expected even if the crop had been correct.

The capture geometry now targets the blank-chat center input text area at x=40%, y=43%, width=27%, height=10% of the selected monitor. This covers the input's left text area, excludes the model picker at the right, and avoids the greeting above. The region is monitor-relative and remains a fixed experimental layout. Active-chat bottom composers are not supported by this specific crop.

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

