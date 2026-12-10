# F005 Architecture Review — D004 Read-only ChatGPT Session Observer

- Task ID: D004-B-SESSION-OBSERVE-001
- Attempt: 1
- Base commit: 5a67e751e7651b280f1f639d8bcba024cdaf6a6a
- Candidate commit: pending
- Builder role: implementation author
- Workspace: GitHub isolated candidate tree and hosted CI; no local Mac worktree was available.
- Rule set: F005 in AGENTS.md at the base revision.
- Scope: new `mac_orchestrator/ui_session_observe.py`, schema v1 and tests.

| F005 dimension | Result | Evidence |
|---|---|---|
| Responsibility separation | passed | Adapter only observes UI metadata. It does not own F003 task lifecycle, F002 delivery, B session state, policy, approval or task dispatch. |
| Architecture layering | passed | OS-specific implementation stays in `mac_orchestrator` runtime adapter. No Core-to-macOS, GitHub, EDA or model dependency was added. |
| Interface decoupling | passed | Versioned JSON result, bounded parser, fixed osascript invocation, injectable subprocess boundary through mocking; schema keeps unknown values explicit. |
| State/data/process boundaries | passed | Read-only; no SQLite access, state writes, task/session binding, lease, delivery or UI action. No stable session ID is inferred. |
| Security and independent acceptance | blocked | No independent Evaluator identity/workspace available. Actual macOS runtime test remains pending. |
| Maintainability / replaceability | passed | Standard library only, fixed executable/script, shell disabled, minimal environment, timeout, output limits, allowlisted fields and stable error codes. |

## Known limitations
- AXTextArea count is only a text-entry candidate signal; it does not prove the ChatGPT composer.
- Composer emptiness is deliberately not read; result is always `unverified`.
- Chat mode remains `unknown`.
- Native-app session ID/URL/window title are not queried. No task/session binding or send is allowed.

## Overall disposition
BLOCKED — not accepted. Builder review only; independent Evaluator and Mac runtime verification are missing.
