# F005 Architecture Review — D004 Versioned Poll Result Contract

- Task ID: D004-B-POLL-CONTRACT-001
- Attempt: 1
- Base commit: 3b1ad3676c26901ac749c3daf44a50242a3fbdbb
- Candidate commit: 936f73e2fd843c0aaabf82e312ed635afe1b36e2
- Builder role: implementation author
- Workspace: isolated GitHub development-branch candidate tree and hosted CI; no local Mac worktree/runner available.
- Rule set: F005 in AGENTS.md at the base revision.
- Scope: mac_orchestrator/poll_once.py, mac_orchestrator/daemon.py, mac_orchestrator/poll_result.schema.json, and related tests.

## Review results

| F005 dimension | Result | Evidence / limitation |
|---|---|---|
| Responsibility separation | passed | Poll producer owns the result envelope; B worker consumes it; F003 remains task-state authority. No UI, delivery or task execution responsibilities added. |
| Architecture layering | passed | Schema and producer/consumer remain inside the D004 adapter layer; no new dependency from Factory Core to GitHub, macOS or ChatGPT. |
| Interface decoupling | passed with limitation | Result now carries schema_version=1; JSON Schema documents the envelope; B rejects unknown/missing versions. Full JSON Schema validation of all fields is not yet wired at runtime and is explicitly deferred. |
| State/data/process boundaries | passed | No database schema changes, second task state store, lease mutation, delivery retry, session action or cross-worker mutable state added. |
| Security and independent acceptance | blocked | Private GitHub inbox and Mac runtime were not exercised; no independent Evaluator identity/workspace reviewed the candidate. |
| Maintainability and replaceability | passed | Versioned contract, bounded fields and fail-closed version handling; tests cover valid results and unknown-version backoff. No third-party dependency introduced. |

## F004 evidence

GitHub Actions run 48464377542 completed successfully on exact candidate 936f73e2fd843c0aaabf82e312ed635afe1b36e2:

- Black-box: 23 passed, 0 failed, 0 skipped.
- White-box: 194 passed, 0 failed, 10 skipped.
- Aggregate coverage: 90.11% statements, 79.84% branches; existing floors passed.
- Main suite: 334 tests, 12 skipped, no failures.
- MCP contract: 14 passed.
- Updater contract: 17 passed.
- Artifacts: black-box 16363265959, white-box 16362042771, coverage 16362846562.

## Overall disposition

BLOCKED — not accepted. Builder-side review and CI pass as recorded. Independent Evaluator review and Mac runtime verification are missing. This candidate does not authorize session creation, prompt submission, persistent installation or unlocking dependent work.
