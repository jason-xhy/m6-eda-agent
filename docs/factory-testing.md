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

The verifier must run from a separately trusted checkout, with a workflow pin supplied by the reviewer, not automatically accepted from the candidate. GitHub's authenticated metadata is the source of artifact provenance, not proof that an untrusted candidate cannot tamper with its tests. The output is a verified CI evidence envelope, not independent evaluator authorization. The Supervisor integration is described below. Evaluator identity and isolation follow F005 in `AGENTS.md`. Current-attempt fencing and live Mac/EDA acceptance remain required where applicable. The local task attempt is supplied by the caller; GitHub run attempt is a distinct value. Do not reuse one CI run as both Builder and independent Evaluator evidence.

The CI evidence verifier is now a fifth white-box coverage target, without reducing the existing floors. Both the verifier and report runner self-tests are included in the dedicated white-box suite; an external CLI contract test uses a disposable fake gh fixture and actual ZIP bytes to check success and tamper rejection. This is an offline interface test, not a live Mac GitHub connection.


## F003 mandatory verified-CI completion (local trust boundary)

A passing F003 evaluation now requires two separately verified GitHub CI runs, one for each role, each with both suite reports matching the same task attempt, immutable candidate and saved Builder submission. Green report-shaped JSON is not sufficient. A trusted local provisioning call configure_ci_policy pins the repository/workflow ID/reviewed workflow blob for a project; it refuses replacement, and a task repository must match. No cloud operation exposes provisioning or verification. The local trusted process calls verify_iteration_ci for each role while the task awaits evaluation; it fetches actual artifacts through the read-only verifier, requires job starts no earlier than the current claim (Builder) or submission (Evaluator), and records exact report/submission digests atomically after rechecking the task. Network reads occur outside the SQLite write transaction. The same GitHub run ID cannot be consumed twice in the local database, including across task IDs. Exact repeated verification is idempotent. Failed/blocked reports can still be recorded and lead to rework or rejection, never acceptance.

A separate CI run for the Evaluator must be arranged on the same candidate. Under F005 in `AGENTS.md`, the project owner may delegate evaluation to a sub-agent with a distinct session identity and a separate read-only candidate snapshot. Record the delegation, session, workspace, report provenance, write scope, and any shared GitHub account or OS UID. Shared credentials do not by themselves block review under that delegation. They do not prove OS-level isolation. The Supervisor verifies report provenance before accepting it, and local trust provisioning and trusted test-code review remain required. A GitHub job supplies CI evidence. The current workflow accepts push runs and does not schedule the second run itself. Existing pre-gate completed rows are historical and require review before use. Tests use a fake external gh process or explicit white-box verifier fixtures. Processes with unrestricted write access to the database or Python runtime are outside this local API's trust model.


The foreground launcher is a sixth white-box coverage target and has dedicated external-process black-box tests for explicit consent and unsupported/SSH environments. CI checks its local locking, worker shutdown, preflight and fixed worker scope. These do not substitute for the real Mac foreground smoke and subsequent independent acceptance.


## F003 governed acceptance candidate (F005 + pinned attestation)

F003 `passed` now also requires both Builder and Evaluator F005 architecture review reports (`factory_core.architecture`) and an Ed25519 attestation signed by an owner-pinned Evaluator key (`mac_companion.evaluator_attestation`, `configure_governance_policy`). This is an implementation candidate pending independent acceptance; see [governed-acceptance.md](governed-acceptance.md).
