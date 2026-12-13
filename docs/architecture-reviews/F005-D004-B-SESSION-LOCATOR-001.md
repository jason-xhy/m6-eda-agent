# F005 Architecture Review — D004 Public AXURL Session Locator

- Task ID: D004-B-SESSION-LOCATOR-001
- Attempt: 1
- Base commit: 7cff4c5ea806097fe74a288be56a15e6b61417f0
- Candidate commit: b312a08460787bdcf76457bca731e5da2a9e7fce
- Builder role: implementation author
- Workspace: GitHub isolated candidate tree and hosted CI; no local Mac worktree was available.
- Rule set: F005 in AGENTS.md at the base revision.
- Scope: `mac_orchestrator/ui_session_observe.py`, schema v2, tests.

| F005 dimension | Result | Evidence |
|---|---|---|
| Responsibility separation | passed | Observer only reads process/window/AX metadata and a public AXURL locator. It does not own F003 lifecycle, F002 delivery, approvals, task dispatch or B session transitions. |
| Architecture layering | passed | OS-specific logic remains in `mac_orchestrator` runtime adapter; no Core, EDA, GitHub SDK, browser storage or model dependency added. |
| Interface decoupling | passed | Schema version 2; parser and URL extraction are separate functions; exact host/path allowlists; raw URL is not returned; CLI redacts the session locator. |
| State/data/process boundaries | passed | Read-only; no database, F003 task-state, F002 delivery, lease, checkpoint or session-registry writes. No task/session binding is claimed. |
| Security and independent acceptance | blocked | No independent Evaluator identity/workspace available. Actual macOS ChatGPT AXURL exposure is not yet tested. |
| Maintainability / replaceability | passed | Standard library only; fixed `/usr/bin/osascript`, no shell, minimal environment, timeout/output limits, strict URL parser, host allowlist, canonical UUID path, unknown states fail closed. |

## Known limitations
- ChatGPT native app may not expose an AXWebArea or AXURL; in that case no locator is returned.
- Only HTTPS ChatGPT hosts and canonical `/c/<UUID>` paths are accepted; other valid route formats are deliberately unsupported until observed and reviewed.
- A returned locator is a UI-observed conversation identifier, not proof that the server will accept future actions or that a task has been bound.
- Composer emptiness and Chat mode remain unverified. No prompt send or UI action is implemented here.

## F004 evidence

GitHub Actions run 48485547877 succeeded on exact candidate `b312a08460787bdcf76457bca731e5da2a9e7fce`:

- Black-box: 42 passed, 0 failed, 0 skipped.
- White-box: 217 passed, 0 failed, 10 skipped.
- Aggregate coverage: 90.22% statements, 80.41% branches; existing floors passed.
- Main suite: 381 tests, 12 skipped, no failures.
- MCP contract: 14 passed.
- Updater contract: 17 passed.
- Artifacts: black-box 16372526585, white-box 16371758184, coverage 16373115578.

## Overall disposition

BLOCKED — not accepted. Builder-side review and hosted CI passed. Independent Evaluator review and actual macOS AXURL runtime verification are missing. No task/session binding, prompt submission, persistent service or dependent task unlock is authorized.
