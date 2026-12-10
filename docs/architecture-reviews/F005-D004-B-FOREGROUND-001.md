# F005 Architecture Review — D004 Daemon B Foreground Inbox Worker

- Task ID: D004-B-FOREGROUND-INBOX-001
- Attempt: 1
- Base commit: 1e1b0381a0b75e6d98479b955fdaf08404e98bba
- Candidate commit: 16acc746d0eb439cf9e8a75fdb43bfaf79cefb98
- Builder role: implementation author
- Workspace: isolated GitHub development-branch candidate tree and hosted CI; no local Mac worktree or GUI runner was available.
- Rule set: F005 in AGENTS.md at the base revision.
- Scope: mac_orchestrator/daemon.py, mac_orchestrator/poll_once.py, mac_companion/local_runtime.py, and their tests.

## Review results

| F005 dimension | Result | Evidence / limitation |
|---|---|---|
| Responsibility separation | passed | B owns inbox polling/intake only. F003 remains the only task-state owner; F002 delivery is untouched. B does not create sessions, submit prompts, execute EDA or evaluate work. |
| Architecture layering | passed | local_runtime is the composition root and registers the mac_orchestrator worker; B depends on the poll_once intake boundary; validated task import calls F003 supervisor APIs. No Core-to-OS/GUI/GitHub dependency was added. |
| Interface decoupling | passed | B worker accepts a Path, threading.Event and injected poll callable; polling is separately exposed as run_once. Backoff and stop behaviour can be tested without GitHub or macOS. The poll result is not yet a separately versioned schema; this is recorded as follow-up work. |
| State/data/process boundaries | passed | One F003 supervisor DB path is passed to B; shared stop event is used. No second task DB, UI action, message send, task replay, or lease reconciliation was added. Existing F003 lease expiry remains interrupted pending explicit reconciliation. |
| Security and independent acceptance | blocked | Private inbox requires local gh authentication and was not accessed in CI. No independent Evaluator identity/workspace reviewed the candidate. No Mac runtime smoke or LaunchAgent installation occurred. |
| Maintainability and replaceability | passed | Standard-library threading, bounded interval/backoff, injected poll function, fixed private repository config and existing schema validation. Unit tests cover stop-before-start, success cadence, bounded backoff/reset, invalid interval and unexpected programming errors. |

## F004 evidence

GitHub Actions run 48463082675 completed successfully on exact candidate 16acc746d0eb439cf9e8a75fdb43bfaf79cefb98:

- Black-box: 23 passed, 0 failed, 0 skipped.
- White-box: 194 passed, 0 failed, 10 skipped.
- Aggregate coverage: 90.11% statements, 79.84% branches; existing floors passed.
- Main suite: 333 tests, 12 skipped, no failures.
- MCP contract: 14 passed.
- Updater contract: 17 passed.
- Artifacts: black-box 16362935056, white-box 16361946709, coverage 16362710613.

## Overall disposition

BLOCKED — not accepted. Builder-side F005 review and F004 CI passed as stated, but independent Evaluator review in a separate identity/workspace is missing. The exact candidate has not been run on the user's Mac. This review does not authorize New Chat interaction, prompt submission, persistent installation or unlocking dependent tasks.
