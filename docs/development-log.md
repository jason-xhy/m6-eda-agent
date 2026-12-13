# 开发记录

## 2026-12-09

- 用户确认已提交赛事报名，随后审核通过。
- 建立独立公开仓库并初始化项目文档、验收草案及 Skill 工作流草案。
- 尚未执行真实 EDA CLI 或模型兼容性测试。
- 下一步：在 Mac 上确认工具版本、官方接口和公开演示工程。

- 赛事报名审核通过（用户提供通知）。
- 初始版本 CI run 48275324854 已成功。新增数据结构校验、参数校验、异常测试及 Mac 只读探测脚本；新版 CI 待确认。真实 EDA 与模型验证仍未执行。

- 复核失败 CI 48275456765：整数 argv 导致 TypeError；f7ed17d 修复。4872310 CI 成功；独立 Python 3.13.5 重建源码并校验五个非空文件 blob SHA，9 项测试通过。真实 EDA 未测。

- 新增快照来源/覆盖范围标记、同版本元器件差异比较、Web 局部探测摘要和只读改版计划；新增 10 项合成数据测试。真实 Web/CLI 未运行，新版 CI 待核实。

- CI run 48277191938 实际日志显示 19 tests OK。新增统一 Python 命令入口、合成演示数据、内存改版模拟及 7 项测试；CLI 入口提交 158e656 CI 成功，完整 26 项结果待核实。真实 EDA 未运行。

- 新增 provider-neutral Agent 工具循环、白名单及步数限制，5 项模拟 provider 测试。CI run 48279970132 成功；真实模型未调用。Mac 交接已更新。

- 模型适配与合成案例：CI 48280328916 日志 36 tests OK。新增模拟审批绑定及合成证据摘要、6 项测试；新版 CI 待核实。真实模型及 EDA 未运行。

- CI 48280568985 日志确认 42 tests OK。新增规范化网表分组比较及四项测试、一键合成案例入口；真实引脚映射及铜箔连通尚未验证。

- HTML 报告 CI 48280982538 成功。Agent 新增只读网表比较工具；新增内存字节备份恢复及五项测试。CI 48281664659 成功。真实文件事务及安全专项审查尚未执行。

- 四层解耦初版 CI 48282684012 成功。新增显式运行装配、独立摘要及两项测试；真实模型和 EDA 组合仍拒绝运行，不静默回退。新版 CI 待核实。

## 2026-12-10 — F006.1 Factory Control Tower architecture

- User requested a project-agnostic, mobile-first task-status and observability platform for iPhone, Mac and Web; a Dotmail address was provided for optional notification design; the actual address is intentionally not stored in this public repository.
- Added `docs/f006-observability.md` and linked it from README. Design contract covers Mac-local F003 as the only task-lifecycle authority; separate F002 delivery state; Watchdog observations; F004/F005/Evaluator evidence; versioned event envelope; freshness and progress semantics; privacy, owner-only read API, mobile dashboard, Dotmail boundaries, staged rollout and acceptance tests.
- Changes are documentation-only. No runtime code, SQLite schema, workflow, permissions, Mac service, LaunchAgent, cloud endpoint, OAuth app or EDA project was changed or deployed.
- Candidate documentation commit: `daa25ca5c6d1f36b9715be93c008b848c48fe3b1`. GitHub Actions run [48450438175](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48450438175) completed successfully on that exact candidate (Python 3.11.18 runner).
- Black-box command: `python -m scripts.run_iteration_suite blackbox --output blackbox-evidence.json`; 23 passed, 0 failed, 0 skipped. Report JSON SHA-256: `78a13867e4adb560c2113f7b0f869c9a3b7c1897e58d96ce5086ecd4a7ed133e`; artifact ZIP SHA-256: `2229dcc4e32e7215a4bb2472cf2327a198d86e2674b9b10a1da7847094e51576`.
- White-box command: `python -m scripts.run_iteration_suite whitebox --output whitebox-evidence.json --coverage-output coverage-runtime.json`; 194 passed, 0 failed, 10 skipped. Aggregate coverage: 90.10% statements, 79.84% branches; existing floors passed. Report JSON SHA-256: `6982ed71c0a7a53d051456dcffdc1f2ee0aab393db2c2e5427c0a1e367430ccb`; artifact ZIP SHA-256: `3e756650570ef734e3ed090827643fb58ed962210d10f6a9957c901e857cfe91`.
- Main suite: 322 tests, 12 skipped, no failures. MCP contract: 14 passed. Updater contract: 17 passed. All five workflow jobs completed successfully.
- Documentation checks: seven relative links resolve; four fenced-code markers are balanced; the JSON event-envelope example parses. F005 Builder self-review found the design preserves capability/data/policy/configuration separation, Core/Runtime/Adapter/Application direction, single-writer state ownership, read-only projection and no browser-held credentials. No code dependency or permission was added.
- Acceptance limitation: no separate independent Evaluator identity/workspace reviewed this candidate; F005 independent review is blocked. CI success is not independent evaluation. No live Mac dashboard, cloud API, Dotmail automation or real EDA acceptance was performed. F006.1 is therefore documented and CI-checked, but not fully accepted and does not unlock F006.2.

- Follow-up correction: removed the actual Dotmail address from the current public-tree version of the F006 design and development log. Historical commits may still contain the old text; this normal follow-up commit does not rewrite Git history.
- Corrected the F006 task-state model against `mac_companion/supervisor.py`: `changes_requested` is an evaluation verdict, not a lifecycle state. F003 returns the task to `ready` when attempts remain, otherwise `failed`; `rejected` maps to `failed`, and `passed` maps to `completed`.
- User supplied a successful GUI iTerm2 read-only UI probe: ChatGPT process present, Accessibility menu enumeration successful, File > New Chat identified, SSH session false, ChatGPT not frontmost. No click, chat creation, prompt submission, Screen Recording permission or other UI action was performed.

## 2026-12-10 — D004 read-only Accessibility adapter (attempt 1)

- Task: `D004-B-UI-READONLY-001`; base `12249bb27a7d975c3d39512538a4378063d5aefb`; candidate `1e1b0381a0b75e6d98479b955fdaf08404e98bba`.
- Implemented a privacy-bounded read-only ChatGPT UI probe in `mac_orchestrator/ui_probe.py`, versioned output contract `mac_orchestrator/ui_probe.schema.json`, and expanded failure/contract tests in `tests/test_mac_orchestrator_ui_probe.py`.
- Output is limited to process presence, frontmost boolean, window count, menu names, New Chat availability and `chat_mode=unknown`. It intentionally drops arbitrary menu item titles, shortcut/modifier fields, frontmost app names, account names and raw AppleScript stderr. It never activates a window or clicks/types/pastes/sends.
- User's prior GUI iTerm2 probe showed Accessibility permission works and `File > New Chat` exists. That probe predates this adapter revision and does not count as a runtime test of the revised code.
- F004 GitHub Actions run [48461626337](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48461626337) completed successfully on the exact candidate: black-box 23 passed/0 failed/0 skipped; white-box 194 passed/0 failed/10 skipped; aggregate coverage 90.10% statements / 79.84% branches; full suite 328 tests, 12 skipped; MCP 14 passed; updater 17 passed. Artifacts: black-box `16361077813`, white-box `16362215641`, coverage `16360524928`.
- No new third-party dependency, database write, task-state transition, network access, GUI action, API call, or permission change was introduced.
- Mac runtime test of this exact adapter remains pending. No New Chat click, session creation, prompt submission, LaunchAgent or background service was performed.
## 2026-12-10 — D004 Daemon B foreground inbox worker (attempt 1)

- Task: D004-B-FOREGROUND-INBOX-001. Base: 1e1b0381a0b75e6d98479b955fdaf08404e98bba. Candidate: 16acc746d0eb439cf9e8a75fdb43bfaf79cefb98.
- Added mac_orchestrator/daemon.py: bounded foreground inbox polling with configurable interval, capped exponential backoff after expected poll failures, reset on success, and stop-event handling.
- Refactored poll_once.py to expose run_once(supervisor_db=...) so the runner supplies the existing F003 SQLite path. Inbox tasks are imported into F003; no second task database was created. The poller explicitly reports sessions_created=0.
- Registered Daemon B as a fourth worker in mac_companion.local_runtime alongside Daemon A, Watchdog and status-sync. All use the same F003 supervisor database and shared stop event. No LaunchAgent, background installation, UI interaction, New Chat click, prompt submission, server changes or API inference was performed.
- F004 GitHub Actions run [48463082675](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48463082675) succeeded on the exact candidate: black-box 23 passed/0 failed/0 skipped; white-box 194 passed/0 failed/10 skipped; statements 90.11%, branches 79.84%; main suite 333 tests, 12 skipped; MCP 14 passed; updater 17 passed. Artifacts: black-box 16362935056, white-box 16361946709, coverage 16362710613.
- Mac foreground-runner execution and private inbox access are not verified; this is source + hosted CI evidence only. Independent Evaluator review is pending, so the iteration is not accepted.
## 2026-12-10 — D004 versioned inbox poll result (attempt 1)

- Task: D004-B-POLL-CONTRACT-001. Base: 3b1ad3676c26901ac749c3daf44a50242a3fbdbb. Candidate: 936f73e2fd843c0aaabf82e312ed635afe1b36e2.
- Added schema_version=1 to successful and failed poll results, a JSON Schema contract at mac_orchestrator/poll_result.schema.json, and a fail-closed worker check: unknown/missing result schema versions are treated as degraded and back off rather than being accepted as a successful poll.
- Added regression tests for schema version output and unknown-version handling. The JSON Schema is a published contract; full JSON Schema runtime validation is not yet wired into the producer/consumer.
- F004 GitHub Actions run [48464377542](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48464377542) succeeded on the exact candidate: black-box 23 passed/0 failed/0 skipped; white-box 194 passed/0 failed/10 skipped; statements 90.11%, branches 79.84%; main suite 334 tests, 12 skipped; MCP 14 passed; updater 17 passed. Artifacts: black-box 16363265959, white-box 16362042771, coverage 16362846562.
- No task execution, message send, UI interaction, API inference, database migration, server configuration or persistent service installation was performed. Independent Evaluator review and Mac runtime verification remain blocked.
## 2026-12-10 — D004 session registry ownership refactor (attempt 1)

- Task: D004-B-SESSION-REGISTRY-001. Base: 38752c65743d34997f6986db258673ac38ca0db1. Candidate: aee8309611528c8bfdf8c89d58bc91abc7522575.
- Refactored mac_orchestrator/registry.py from a duplicate task-status registry into a B-owned session-metadata registry. New APIs: claim_session, transition_session, get_session.
- B registry now stores only manifest digest, ChatGPT UI backend, session-only phase, session reference, stable error code and timestamps. It no longer stores accepted/completed/failed task lifecycle states. F003 remains the sole authority for task status, attempt, lease, checkpoint, evaluation and task event history.
- Session ambiguity is represented by unknown and requires an explicit reconciliation flag before leaving that state. Session references cannot be replaced after binding. The registry requires a private 0700 parent directory and uses SQLite WAL.
- The legacy tasks table, if present in an existing registry DB, is intentionally not dropped or migrated by this change; the new code does not read or write it. A controlled migration/backup plan is required before any existing local DB is repurposed.
- F004 GitHub Actions run [48465264363](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48465264363) succeeded on exact candidate: black-box 23 passed/0 failed/0 skipped; white-box 194 passed/0 failed/10 skipped; statements 90.11%, branches 79.84%; main suite 336 tests, 12 skipped; MCP 14 passed; updater 17 passed. Artifacts: black-box 16362974630, white-box 16363187260, coverage 16363391780.
- No Mac runtime, private inbox, ChatGPT UI, session creation, prompt submission, API inference, database migration, LaunchAgent or server change was performed. Independent Evaluator review remains blocked.

## 2026-12-10 — D004 read-only ChatGPT session observer (attempt 1)

- Task: D004-B-SESSION-OBSERVE-001. Base: `5a67e751e7651b280f1f639d8bcba024cdaf6a6a`.
- Operator visual confirmation: a new blank Chat appeared and the composer was empty after the one-shot menu action. This is operator-supplied visual evidence only; no stable conversation identifier was obtained and no task/session binding is claimed.
- Added `mac_orchestrator/ui_session_observe.py`, a read-only local GUI Accessibility adapter, JSON Schema v1 at `mac_orchestrator/ui_session_observe.schema.json`, unit tests and black-box CLI tests.
- Adapter reads only process/window count, frontmost boolean, accessibility element count and AXRole=AXTextArea count. It does not read AXValue, text, titles, URLs, conversation history, clipboard, account labels, cookies or app storage. It never activates, clicks, types, pastes or submits. It reports `composer_empty=unverified`, `chat_mode=unknown`, `session_ref=null`, `session_ref_verified=false`.
- Hosted CI and mocked AppleScript tests do not prove this adapter works on macOS. Actual Mac runtime observation remains pending. No prompt submission, session binding, F002 delivery claim, LaunchAgent or background service was performed.

## 2026-12-10 — D004 read-only ChatGPT session observer (attempt 1)

- Task: D004-B-SESSION-OBSERVE-001. Base: `5a67e751e7651b280f1f639d8bcba024cdaf6a6a`. Candidate: `5f989bd471a63133796d0cb8aed09df765d315d0`.
- User confirmed that the blank-chat action on the prior candidate visibly created a new blank chat and that the composer was empty. This is a human visual confirmation, not a machine-verified conversation ID or task/session binding.
- Added `mac_orchestrator/ui_session_observe.py`, schema v1, white-box tests and black-box CLI refusal test. The adapter is read-only and restricted to the logged-in local macOS GUI session. It reports only frontmost boolean, window count, Accessibility element count and AXTextArea count. It never reads AXValue, composer contents, titles, URLs, history, clipboard, account labels, cookies or app storage; never activates/clicks/types/pastes/sends.
- Deliberately reports composer emptiness as unverified, Chat mode unknown, session_ref null/unverified, and all send/API/UI-action flags false. No task/session binding or F002 delivery claim is made.
- F004 GitHub Actions run [48484022062](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48484022062) succeeded on exact candidate `5f989bd471a63133796d0cb8aed09df765d315d0`: black-box 42 passed/0 failed/0 skipped; white-box 217 passed/0 failed/10 skipped; statements 90.22%, branches 80.41%; main suite 376 tests, 12 skipped; MCP 14 passed; updater 17 passed. Artifacts: black-box 16371945898, white-box 16371242114, coverage 16371481654.
- The first CI attempt (run 48483933474) exposed one over-broad static test token matching the variable name `frontmostFlag`; the test was narrowed to forbid the actual AppleScript write form `set frontmost of`, and the fresh run above passed.
- No Mac runtime execution of this new observer has yet occurred. The operator's successful blank-chat visual confirmation is not an observer runtime test. Independent Evaluator identity/workspace remains unavailable, so the iteration is blocked and not accepted.

## 2026-12-10 — D004 public AXURL session locator (attempt 1)

- Task: D004-B-SESSION-LOCATOR-001. Base: `7cff4c5ea806097fe74a288be56a15e6b61417f0`. Candidate: `b312a08460787bdcf76457bca731e5da2a9e7fce`.
- Research basis: Apple documents `NSAccessibilityURLAttribute` as the URL associated with an Accessibility element; WebKit exposes it on WebArea elements. The adapter reads `AXURL` only for exactly one `AXWebArea` in the one ChatGPT window.
- URL handling: parse in memory; accept only HTTPS on `chatgpt.com` or `chat.openai.com` and canonical `/c/<UUID>` path. Never return/log raw URL, query, fragment, credentials, or raw session ID in CLI output. In-process result can provide the locator to the local B registry; CLI prints only `session_ref_present`.
- No WebArea/URL, blank-chat root URL, unsupported path, untrusted host, multiple windows/WebAreas, or malformed ID returns no locator. Composer emptiness and Chat mode remain unverified. No prompt, model request, API call, UI action, F003 write or F002 delivery claim.
- F004 GitHub Actions run [48485547877](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48485547877) succeeded on exact candidate: black-box 42 passed/0 failed/0 skipped; white-box 217 passed/0 failed/10 skipped; statements 90.22%, branches 80.41%; main suite 381 tests, 12 skipped; MCP 14 passed; updater 17 passed. Artifacts: black-box 16372526585, white-box 16371758184, coverage 16373115578.
- Actual ChatGPT macOS AXURL exposure remains untested. A syntactically valid AXURL locator is not yet a verified task/session binding. Independent Evaluator review remains blocked.

## 2026-12-10 — D004 OCR-first cross-platform visual observer (attempt 1)

- Task: D004-B-OCR-OBSERVER-001. Base: 40ce3893f080435ccd8e7ba7b436ebcbb63517cf.
- User directed that the native-app observer should use OCR because the previous design depended too heavily on macOS Accessibility/AXURL.
- Added mac_orchestrator/visual_observer.py: provider-neutral ScreenCaptureProvider/OCRProvider protocols, MSS capture adapter, offline Tesseract TSV adapter, strict in-memory crops, allowlisted New Chat/composer-placeholder classification and versioned result contract.
- Only two fixed regions are OCR'd: top-left navigation strip and lower composer strip. The central message-history region is not sent to OCR. Screenshots are never persisted; arbitrary OCR words are never returned or logged. No click, typing, paste, prompt submission, session binding, API call or task-state mutation is performed.
- Added requirements-visual.txt as an optional dependency declaration; no package or binary was installed. macOS Screen Recording permission has not been requested/granted. Actual Mac runtime capture remains pending.
- The earlier Mac observation status=no_web_area remains evidence that the AXWebArea strategy is unavailable in this client. This OCR observer is a separate candidate and has not yet run on the Mac.
- F004 and F005 exact-candidate verification pending.

## 2026-12-10 — D004 OCR-first observer: exact-candidate validation

- Final candidate: `8eb3f82dadceaf3b75439606a73a7811890a404d`.
- F004 run [48493228913](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48493228913): black-box 43/43 pass; white-box 324 pass, 10 skipped, 0 failed; main suite 399 tests, 12 skipped; MCP 14 pass; updater 17 pass.
- Coverage gate: aggregate 88.81% statements / 79.25% branches. The new `mac_orchestrator/visual_observer.py` is explicitly included and has 77.34% statement / 66.67% branch coverage; per-file floors 65% / 45% passed.
- F004 harness updated so white-box discovery includes `test_mac_orchestrator*.py` and coverage targets include the visual observer. A regression test ensures the visual observer tests remain in white-box discovery.
- Artifacts: black-box 16375676319 (SHA-256 `2fca4fb2fbdbf75ea1dce0f3492204044865badece51657574e81b0a043379d9`); white-box 16374344321 (SHA-256 `0f0987057254788834b7bc99618a8649869e583e82db0250473419e1be1b30a2`); coverage 16375871126 (SHA-256 `5770deb23affbcafafb0cf1526a5229ce82f5d200f160c8b6ddc753ae0268b03`). Downloaded evidence JSONs bind to the exact candidate.
- Failed attempts are preserved: 48492064835 (CSV field-size error in direct parser path), 48492788780 (coverage target not yet wired), 48493051814 (nested TestSuite test helper bug). Fixes were followed by a fresh successful run; no old evidence was reused.
- F005 builder review completed for all six dimensions; independent Evaluator remains blocked. No Mac runtime OCR, package installation, Screen Recording permission, click, prompt send, session binding, API call, LaunchAgent or server change has occurred.

## 2026-12-10 — D004 regional capture privacy correction

- Operator supplied actual dependency verification: MSS 10.2.0 import succeeded in an isolated virtual environment; Tesseract 5.5.5 via MacPorts with eng and chi_sim available on Intel macOS 15.8.3. No dependency upgrade requested.
- Base: ccd037f9be8ee0858b2f513ed71b9f8f6802b6d2. Candidate changes only the OCR observation boundary, its tests, schema and documentation. The capture adapter now requests two validated rectangles directly, preflights both, bounds returned pixel dimensions and rejects malformed RGB; 1x/2x pixel scaling is supported. No application-level full-monitor grab. CLI requires explicit capture confirmation and rejects SSH; no screenshot or UI action was performed during development.
- Fixed regions are not a verified window boundary. Actual screen content, screen permission, backend implementation and macOS runtime behavior remain unverified. F003/F002/B Registry untouched. F004 CI and F005 independent review pending; no deployment or downstream unlock.

## F004 evidence — regional capture correction

Exact source candidate: `e3c4064d67ff4844e0c420d965942242df171164`; baseline `ccd037f9be8ee0858b2f513ed71b9f8f6802b6d2`. Initial CI 48506435754 on 71da192b failed the synthetic memory-budget assertion because even the largest allowed logical rectangle was below 32 MiB. The test fixture was corrected to make only the second rectangle exceed a synthetic budget. Production limits and existing coverage gates were not weakened.

Run [48506563334](https://github.com/jason-xhy/m6-eda-agent/actions/runs/48506563334), attempt 1, all five jobs passed. Black-box 45 passed/0 skipped; white-box 331 passed/10 skipped; main suite 406 tests/12 skipped (394 passed); MCP 14 passed; updater 17 passed. Aggregate statement/branch coverage 90.28%/80.59%; visual observer 90.23%/80.77% (194/215 statements, 63/78 branches).

Downloaded and checked ZIP SHA-256 against job logs; parsed both report JSONs, which bind the candidate and run above. Artifact evidence:

| Artifact ID | ZIP SHA-256 | JSON SHA-256 |
|---|---|---|
| 16384416009 | 53e98585f493c3fc8ad114757b2b8ab747e0acc6b0eefcbedd7d2c1ac72bd5f2 | 70e7d440b3334b270bda0dbac46781419726a7dadf22c60fb0bae6d0bf1ff7c7 |
| 16384960756 | abdc2d03fbc211d7585ce42330def8358145e8dd539108d9b8439c71c874bb0a | 2c1e67a9cd2881bca6589fb82fd6fc41b85cbaa2922575615ab7b1d9cf51db6d |
| 16384585692 | 1e289a2b8e7f92c84c3ae9935a107eb352cccefdce15286f91663f8dac1d663f | 08c6ce4212b92b772c2d103580e3d2e6dd0b3efebd69c8ba4787e2fd63b3f437 |

Builder review: docs/architecture-reviews/F005-D004-B-OCR-REGIONAL-001.md. Independent evaluation and Mac visual observation pending. No downstream unlock.

## 2026-12-10 — D004 safe monitor and OCR diagnostics

- User's first Mac capture at candidate e3c4064d returned `not_detected` with both anchors missing and no error code. The permission prompt had appeared on first attempt and not on second; this does not independently prove the persisted permission state.
- Implemented physical monitor inventory without pixel capture, explicit `--monitor-index`, and opt-in `--diagnostics` exposing only selected monitor/region geometry, OCR word counts and confidence buckets. No OCR words, screenshots, account labels, URLs or window metadata are emitted.
- Tesseract TSV parser now retains bounded confidence-tagged word objects in memory so the observer can report aggregate confidence buckets; anchor matching still applies the configured minimum confidence. Raw text remains transient and is not included in diagnostics.
- Multi-monitor capture remains opt-in per selected index; there is no automatic OCR scan across displays. F003/F002/B Registry remain untouched. No actual capture or permission change performed during implementation.
- Exact-candidate F004 and F005 evidence pending.

## 2026-12-10 — D004 diagnostics refinement

- Added coarse per-region pixel-activity buckets to safe diagnostics so an almost-black capture can be distinguished from a populated region without returning image pixels. Buckets: near_black/sparse/moderate/dense. No image, raw OCR text or color values are exposed.
- Tightened JSON Schema for capture metadata: exact monitor/region geometry fields only; OCR diagnostics restricted to word counts, confidence buckets and coarse activity.
- This is a follow-up candidate to afd2e41a92057a5d2c491633b14545a554092db1; fresh F004/F005 validation required.

## 2026-12-10 — D004 monitor selection and safe OCR diagnostics (attempt 1)

- User-reported runtime evidence: candidate `e3c4064d67ff4844e0c420d965942242df171164` initially displayed a Screen Recording permission request; after visiting System Settings, rerun completed with `status=not_detected`, both anchors not detected, and no error_code. The prompt did not reappear. This does not prove whether permission was granted, which monitor was selected, or whether the fixed crops contained the target controls.
- Implemented `MSSCaptureProvider.list_monitors()` to enumerate physical display geometry without calling `grab`; added CLI `--list-monitors`, explicit `--monitor-index N`, and opt-in `--diagnostics`.
- Diagnostics contain only selected display geometry, two bounded capture rectangles and pixel dimensions, OCR word counts, confidence buckets and coarse pixel-activity buckets. No OCR text, screenshot bytes, arbitrary pixel values, account labels, URLs or conversation content is returned. No automatic multi-monitor OCR scan.
- Tesseract TSV parser retains bounded OCR word records in memory (including confidence values) so aggregate counts/buckets can be computed. Anchor matching still applies the configured confidence threshold. Raw words are discarded after classification.
- Code candidate `35a71ee19ce8c37fdea92eb71a7d2f91f38d6727` passed F004 run 48512780700: black-box 46/0/0; white-box 338/0/10 skipped; main 413 tests/12 skipped; MCP 14; updater 17; aggregate 89.98% statements/80.94% branches; visual observer 88.26%/83.33%. Artifacts 16386428918, 16387107152, 16387347051; ZIP SHA-256 recorded in this log.
- First run 48511998643 failed because newly added tests had stale CaptureResult fixtures and a missing json import; those were corrected. Candidate `afd2e41a92057a5d2c491633b14545a554092db1` then passed run 48512236742. A final coarse pixel-activity bucket was added and retested in run 48512780700.
- No actual Mac screenshot was taken by the builder; no UI action, session binding, F003/F002 write, API call, package install, permission change, LaunchAgent, server change or automation resume. Independent Evaluator remains unavailable.

## 2026-12-10 — D004 conservative composer placeholder matching

- User-provided Mac diagnostic on candidate ddc34551af24f32e0e84f450e4bfdf60e8341301: navigation anchor visible; navigation OCR 20 words (6 below 65, 6 at 65-84, 8 at 85+); composer OCR 6 words (2 below 65, 4 at 65-84, 0 at 85+); composer placeholder not detected; overall partial. No screenshot or raw OCR text was provided.
- Expanded exact-line allowlist for common English/Chinese composer placeholders. Composer classifier now reports only matched_at_65, matched_at_50 or not_matched. Exact full-line match at >=65 is required for positive placeholder; 50-64 match is diagnostic only and keeps status partial. Text fragments across different OCR lines are never combined.
- No raw OCR text, image, screenshot or private UI content is logged or returned. No click, send, API, session binding, task state or F002/F003 changes.
- Fresh F004 black-box/white-box and F005 review pending.

## 2026-12-10 — D004 composer placeholder matching confidence tiers

- Actual Mac evidence supplied by user at candidate ddc34551af24f32e0e84f450e4bfdf60e8341301: navigation anchor visible; nav OCR 20 words (6 below 65, 6 at 65-84, 8 at 85+); composer OCR 6 words (2 below 65, 4 at 65-84, 0 at 85+); composer placeholder not detected; status partial. User did not provide recognized words or screenshot.
- Code candidate 5874ec4d0d8ad823bc29685ed21d6be278a7604f: added English/Chinese placeholder allowlist, exact normalized whole-line matching, line-boundary protection and confidence tiers. >=65 exact match is the only positive placeholder; 50-64 is diagnostic-only and remains partial; <50 or no match returns not_matched. No OCR text is returned or logged.
- F004 run 48518626739 on exact candidate: black-box 46 passed; white-box 346 passed/10 skipped; main suite 421/12 skipped; MCP 14; updater 17; aggregate coverage 90.09% statements/81.25% branches; visual observer 88.05%/85.19%. Artifacts 16390972459, 16390348737, 16391483398. ZIP SHA-256: cd463a322aa9f29fda5566780ef635d0b5a91b54f8f41eb1be7a5599d8b2c4f4 (blackbox), 311c2c0d5398b6a5e291e6ec70e20a51634106df024d3c7d18098517ff298da2 (whitebox), acfaca475c44b3dbd41f367b7f712ef72cb52d194c8dc33153cf2382b1c2f659 (coverage). Extracted evidence JSONs bind to exact candidate and run.
- Initial CI run 48518420604 failed because a regression test omitted the COMPOSER_PLACEHOLDERS import; fixed in 5874ec4d0d8ad823bc29685ed21d6be278a7604f and all suites rerun fresh. No earlier run substituted.
- No UI interaction, prompt submission, API, session binding, F003/F002 write, package change or permission change. Independent Evaluator and actual Mac test of this exact candidate remain pending.

## 2026-12-10 — D004 observation schema version 2

- Follow-up contract correction: adding composer_match_tier changes the observation payload, so SCHEMA_VERSION and schema $id were advanced from v1 to v2. CLI contract tests were updated. No consumer silently assumes the v1 payload.
- Code candidate before version correction: 5874ec4d0d8ad823bc29685ed21d6be278a7604f; its CI run 48518626739 passed. Current v2 candidate requires a fresh full F004 run.

## 2026-12-10 — D004 observation contract v2 validation

- Exact candidate: 36032682fb8e65647a19180ae449eb3e041c70c9. Schema version advanced to v2 when composer_match_tier was added; tests and JSON Schema assert v2.
- F004 run 48519465790: black-box 46 passed; white-box 346 passed/10 skipped; main suite 421/12 skipped; MCP 14; updater 17; aggregate coverage 90.09% statements/81.25% branches; visual observer 89.07% statements/85.19% branches. All five jobs succeeded.
- Artifacts 16388809552 (black-box), 16390699951 (white-box), 16391129847 (coverage). ZIP SHA-256: a809d967e3792c68a99a2ca121f4f6735dc63118240d95dfd402a9e59da3426d; 8ad74908974dc0409c794b0ac8f62d76d907935c29b1001525c0f9b582cb5d03; ba7e42eedc764d7cf1ae3dc0b34659c5d22336ee2eff6651b8a58f5fdaf1f2b1. Extracted suite evidence confirms exact candidate and run; coverage gate true.
- The preceding v1 candidate 5874ec4d0d8ad823bc29685ed21d6be278a7604f passed run 48518626739. The schema v2 change was separately re-run on 36032682; no old evidence substituted.
- Mac visual runtime for v2 remains pending. Independent Evaluator unavailable; blocked. No interaction, prompt send, API, session binding, task state mutation or installation.

## 2026-12-10 — D004 centered blank-chat composer crop

- User supplied a screenshot of the exact ChatGPT Mac blank-chat landing screen. The visible composer is centered around 45–49% of display height, while the prior crop began at 78%; therefore the OCR crop was geometrically wrong.
- The screenshot also visibly contained operator-entered text `OCR测试` in the composer. The field was not empty, so placeholder detection was not expected even with a correct crop.
- Corrected only the composer capture rectangle to x=40%, y=43%, width=27%, height=10% of the selected monitor. This targets the input text area and excludes the model selector to the right. Navigation region unchanged. No OCR raw text, screenshot, click, prompt, API, session binding or task-state write.
- Added geometry regression tests for the observed 1680x1050 monitor and to ensure the crop is centered rather than at the bottom.
- Exact-candidate F004 and F005 review pending. Mac runtime test of this corrected crop pending.

## 2026-12-10 — Centered composer crop test correction

- Candidate b119b2b3f760f4f93b862d616f8375e9df43761c changed the composer region from the bottom 70%x22% crop to a centered 27%x10% crop based on the user screenshot.
- First F004 run 48522648074: black-box/updater/MCP succeeded; white-box failed because a pre-existing memory-budget test still assumed the old, much larger bottom composer region. The production geometry check behaved correctly; the fixture's claim that only the composer region exceeded the artificial limit was no longer true.
- Corrected the test to assert the navigation region's budget is rejected before any grab (100,000-byte synthetic budget). No production limits were weakened. A fresh full F004 run is required.

## 2026-12-10 — D004 screenshot-grounded centered composer correction

- User supplied screenshot of ChatGPT macOS blank-chat landing screen. The navigation anchor is visible. The composer is centered around 45–49% screen height; previous crop started at 78%, so it did not include the composer.
- Screenshot also shows operator-entered text `OCR测试` in the composer. The composer was not empty; placeholder matching should not succeed until that text is cleared. No screenshot was stored by the observer; screenshot is user-provided evidence.
- Candidate `9e0a99220f675d253614117092d0a7401ea724ad` changes composer region to x=40%, y=43%, width=27%, height=10%; excludes right-side model picker. Navigation crop unchanged. Active conversation bottom composer remains outside scope.
- F004 run 48522881268: black-box 46 pass; white-box 348 pass/10 skipped; main suite 423 tests/12 skipped; MCP 14; updater 17; aggregate 90.09%/81.25%; visual observer 89.07%/85.19%. Artifacts 16391812727, 16393636425, 16392039570. Downloaded ZIP SHA-256: 24bb7c5ff9ea7e23d9c8964b34747ac716b11c27cba9a54ddeeb66afd8b5d597, 5e7828240b5da315f94529360a8d4f56d9527fc488556578bce082fc25bd4b0d, 16fbb3838bf327bf7ebace3b3c194e4a383b358fbe79d0b1999eba4545456929. Evidence JSONs bind to exact candidate/run.
- Initial run 48522648074 failed one white-box fixture after the region became smaller. Corrected test only; no production limits lowered. Fresh full run 48522881268 passed.
- No UI action, prompt send, API, session binding, F003/F002 write, package or permission change. Independent Evaluator and Mac runtime on this exact crop pending.

## 2026-12-13 — M6 EDA `.eprj3` 适配器、实机 CLI / 零付费模型验证与 F006 本地只读控制塔

- 交付 `m6eda/eprj3.py`、`m6eda/eprj3_revision.py`、`m6eda/lceda_cli.py`、`m6eda/cli_provider.py` 与 3 个公开合成 `.eprj3` 工程案例（`examples/eprj3/case1_component_audit`、`case2_sch_pcb_consistency`、`case3_controlled_revision`）。
- 本机实测 `JLCEDA Pro 4.1.128.eafc08c8`（`HALF_OFFLINE`）完成全部 3 个案例的 `format validate`（`error=0`）、`--headless` 专场打开/图页激活/只读回读/关闭及 Case 3 改版前后网表与阻值对比（宿主已有会话 `28 == 28` 零扰动，源目录 SHA-256 不变），详见 `docs/eprj3-live-acceptance.md`。
- 完成零 OpenAI API 付费约束下的 `agy-cli 1.5.30` 与 `mock` 基线跨 3 案例闭环实测，并如实记录 `codex-cli 0.174.0` 配额受限与 `claude-cli 2.1.333` 402 余额不足边界。
- 交付 `f006_tower/` 本地只读状态投影与 `127.0.0.1` 移动端自适应只读 HTTP 看板，覆盖 `docs/f006-observability.md` §13 全部 16 项黑盒与白盒故障注入用例。
- 同步建立 `docs/project-obligations.json` 与 `tests/test_project_obligations_closure.py` 实现全树 `git ls-files` 规范文档闭环核查；`factory_core/*.py`（9 文件）与 TCB 路径保持 0 diff。
- 新增 `scripts/record_contest_demo.py`、`docs/contest-demo-video.md` 与 `m6eda/cli_provider.py` `gemini-cli` 通道；完成 1080p 隐私安全版参赛演示视频生成、跨模型零计费实测对比（`agy-cli` `gemini-4-neon-medium` 与 `mock` 3/3 PASS；`claude-sonnet-5-5-medium` 429、`codex-cli`、`claude-cli` 与 `gemini-cli` 边界如实归档）及全仓 58 份规范文档一致性收口。
