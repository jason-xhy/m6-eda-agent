# F005 Architecture Review — D004 Session Registry Ownership Refactor

- Task ID: D004-B-SESSION-REGISTRY-001
- Attempt: 1
- Base commit: 38752c65743d34997f6986db258673ac38ca0db1
- Candidate commit: aee8309611528c8bfdf8c89d58bc91abc7522575
- Builder role: implementation author
- Workspace: isolated GitHub development-branch candidate tree and hosted CI; no local Mac worktree/runner available.
- Rule set: F005 in AGENTS.md at the base revision.
- Scope: mac_orchestrator/registry.py and tests/test_mac_orchestrator_registry.py.

## Review results

| F005 dimension | Result | Evidence / limitation |
|---|---|---|
| Responsibility separation | passed | B registry now owns only B session metadata. F003 task lifecycle, attempts, leases, checkpoints, evaluations and events remain untouched and authoritative. |
| Architecture layering | passed | Session registry remains in the D004 adapter/runtime area and uses the standard library SQLite API. No Factory Core dependency on ChatGPT, macOS GUI or GitHub was introduced. |
| Interface decoupling | passed | Public APIs distinguish claim_session, transition_session and get_session. Session-only state names are separate from F003 lifecycle names. Session reference and stable error code have bounded formats. |
| State/data/process boundaries | passed with migration limitation | New code reads/writes only the sessions table. Existing legacy tasks table is not deleted or migrated and is intentionally left dormant; before reusing an existing local DB, a backup and explicit migration plan are required. Unknown UI outcomes are fenced pending explicit reconciliation. |
| Security and independent acceptance | blocked | No independent Evaluator identity/workspace reviewed this candidate. No Mac runtime test or actual local DB migration was performed. |
| Maintainability and replaceability | passed | Standard-library SQLite, private directory requirement, WAL, atomic transactions, idempotent manifest claim, immutable session binding and tests for replay, invalid backend, unknown-state reconciliation and terminal transitions. |

## F004 evidence

GitHub Actions run 48465264363 completed successfully on exact candidate aee8309611528c8bfdf8c89d58bc91abc7522575:

- Black-box: 23 passed, 0 failed, 0 skipped.
- White-box: 194 passed, 0 failed, 10 skipped.
- Aggregate coverage: 90.11% statements, 79.84% branches; existing floors passed.
- Main suite: 336 tests, 12 skipped, no failures.
- MCP contract: 14 passed.
- Updater contract: 17 passed.
- Artifacts: black-box 16362974630, white-box 16363187260, coverage 16363391780.

## Overall disposition

BLOCKED — not accepted. Builder-side review and CI pass as recorded. Independent Evaluator review and Mac runtime verification are missing. No existing local database migration, session creation, prompt submission or persistent installation is authorized by this iteration.
