# F004 — Factory test quality gates

Status: initial executable CI checks for the runtime pilot; not independent human evaluation or real Mac/EDA acceptance.

## Policy for every project

The specification writer defines behavioral acceptance cases before implementation. Black-box tests exercise a public API, CLI, or GUI with valid, invalid, boundary, and restart/failure scenarios without inspecting private implementation details. White-box tests inspect code, state transitions, error paths, data integrity, concurrency and branch coverage. Neither replaces the other. Integration, fault injection, regression, security, and real-environment acceptance are additional orthogonal checks.

The Builder runs tests in an isolated worktree. The independent Evaluator must test the same immutable candidate revision from a separate read-only worktree, retain the commands, environment, results, artifact digests, coverage, and skip reasons. A failed, absent, or unverified required test blocks acceptance. The Builder may not remove a failing test or lower a threshold to obtain a green result. Changes to requirements, thresholds, or waivers require independent review. Coverage cannot prove safety or correctness. A passing CI job is not proof of independent evaluator identity, and a simulated EDA case is not proof of real integration.

## Initial implementation

- blackbox-contract: real Python CLI processes in disposable directories; tests watchdog exit codes, fresh/empty state, persisted timeouts on restart, invalid parameters, sanitized output, and malformed status snapshot rejection. Runs the existing offline M6 EDA CLI tests as well.
- whitebox-coverage: coverage.py with branch instrumentation over supervisor.py, delivery.py, watchdog.py, status_sync.py. Includes existing companion tests and explicit faults between durable state transitions, failure before status publication, expired ownership, ambiguous message acknowledgement, and invalid timestamps.
- Initial aggregate floors: statement coverage 80%, branch coverage 65%. Per-file floors: 65% statement and 45% branch coverage. These are provisional engineering baselines for the four named modules, not whole repository coverage or final acceptance. CI fails on missing modules/branch data or below-floor coverage. The JSON report is retained as an artifact for 14 days.
- The preexisting main test, MCP and updater contract jobs remain unchanged. Optional dependency skips must still be accounted for by their dedicated jobs.
- The new CI jobs are executable checks on the development branch; they have not been added to the protected main ruleset. The F003 runtime evaluator still needs a trusted evidence binding before these checks become a mandatory runtime transition.

## Next acceptance work

Extend black-box cases to live Mac A/B/Watchdog/GUI sessions, GitHub status and outbox roundtrips, authenticated EDA read-only extraction from the dedicated public demonstration project, and interrupted upgrades with rollback. Introduce white-box branch coverage for the remaining updater, transport, policy, and adapter code after measuring baselines. Add concurrency/lease-fencing tests, mutation testing and resource/soak tests. Do not access private projects or use paid inference APIs.
