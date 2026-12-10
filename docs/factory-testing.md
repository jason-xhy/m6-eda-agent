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
- The new CI jobs are executable checks on the development branch; they have not been added to the protected main ruleset. F003 now structurally binds both test reports to the current iteration and candidate revision. A trusted report-producing runner and identity verification remain required for deployment.

## Next acceptance work

Extend black-box cases to live Mac A/B/Watchdog/GUI sessions, GitHub status and outbox roundtrips, authenticated EDA read-only extraction from the dedicated public demonstration project, and interrupted upgrades with rollback. Introduce white-box branch coverage for the remaining updater, transport, policy, and adapter code after measuring baselines. Add concurrency/lease-fencing tests, mutation testing and resource/soak tests. Do not access private projects or use paid inference APIs.


## Every iteration, not only final acceptance

Before implementation, define requirements-driven black-box cases and implementation-driven white-box cases. For each runnable candidate, run both suites, record the current task attempt and exact candidate commit, and preserve both outcomes even on failure. A blocked suite is a blocker, not a waiver. The Evaluator runs independent checks on the same revision and reviews logs, coverage, and skip reasons. A candidate may be reworked after failure; the next attempt must produce fresh reports for both suites, even if only a small fix was made. Downstream tasks cannot be unlocked until the current task passes the full gate.

F003 implements a mandatory local metadata gate. Builder submission requires an evidence object containing iteration_tests with attempt, candidate_commit, blackbox and whitebox. Each suite carries status (passed/failed/blocked), run_ref, report_sha256, passed, failed and skipped counts. A passing report needs at least one executed passing test and zero failures. Distinct run references are required for the two suites and for the Evaluator; a run reference cannot be reused for a later attempt of the same task. The submitted report metadata is stored with a digest, and the Evaluator must use the same candidate commit and attempt. Completion requires all four suite reports (Builder and Evaluator black/white) to pass. An unsuccessful or blocked iteration may receive changes_requested or rejected, with fresh review evidence; it cannot be accepted. Pre-gate awaiting-evaluation records lacking submissions must be explicitly requeued or rejected with reason LEGACY_MISSING_ITERATION_TESTS, never silently passed.

This gate validates structure, state and binding, not the authenticity of a claimed GitHub run, actual report bytes, or actor identity. Those must be verified by an authorized independent runner before a real completion is trusted. No production evaluator is connected yet. The report metadata in the regression tests is synthetic; the CI runs executing those tests are real. The CI checks remain triggered on every push and PR, not only at release.


## CI-produced evidence and read-only verification

Each blackbox-contract and whitebox-coverage run now emits a separate JSON report artifact named iteration-blackbox-N / iteration-whitebox-N (N is the GitHub run attempt). Reports come from actual unittest result counters, not model-provided values. The whitebox report only passes when the unchanged coverage floors pass. All-skipped runs and infrastructure errors are blocked. The runner checks the checkout against GITHUB_SHA and checks tracked files for modifications. The existing coverage artifact is retained. Test fixtures that intentionally fail are runner self-tests, not CI failures.

The read-only mac_companion.ci_evidence verifier accepts an operator-pinned repository, workflow ID and reviewed workflow blob SHA, candidate commit, GitHub run ID and task attempt. It reads GitHub via gh, checks exact completed push run, repository, workflow file, attempt, successful distinct jobs, artifact origin, SHA-256 ZIP digest and strict JSON reports. It reads a single bounded archive member without extraction, then derives F003 report hashes and counts. No candidate execution or model request is performed. Missing/expired artifacts, changed workflows, incomplete runs, wrong commits, conflicting identities or insufficient test coverage fail closed.

The verifier must run from a separately trusted checkout, with a workflow pin supplied by the reviewer, not automatically accepted from the candidate. GitHub's authenticated metadata is the source of artifact provenance, not proof that an untrusted candidate cannot tamper with its tests. The output is a verified CI evidence envelope, not independent evaluator authorization. It has not been connected to the F003 completion API; the existing metadata-only API remains a deployment blocker. Separate identity authentication, isolation, current-attempt fencing and live Mac/EDA acceptance remain required. The local task attempt is supplied by the caller; GitHub run attempt is a distinct value. Do not reuse one CI run as both Builder and independent Evaluator evidence.

The CI evidence verifier is now a fifth white-box coverage target, without reducing the existing floors. Both the verifier and report runner self-tests are included in the dedicated white-box suite; an external CLI contract test uses a disposable fake gh fixture and actual ZIP bytes to check success and tamper rejection. This is an offline interface test, not a live Mac GitHub connection.
