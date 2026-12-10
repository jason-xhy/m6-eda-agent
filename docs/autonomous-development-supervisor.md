# F003 — Autonomous Development Supervisor

Status: first durable supervisor state engine implemented and CI-tested. It is not a running background service and does not itself perform model inference, create ChatGPT sessions, execute arbitrary code, or install/update daemons.

## Purpose

F003 makes engineering work resumable across ChatGPT conversation endings, Mac restarts, and transport interruptions. It owns the durable task backlog and state transitions. It delegates reasoning to an authorized ChatGPT Chat session and execution to an independently authorized Builder/adapter.

The supervisor is project-agnostic: a task carries a project ID, task kind, objective, acceptance criteria, constraints, required capability IDs, and declarative JSON payload. It does not carry shell commands, scripts, arbitrary executable paths, or dynamic code.

## Implemented state engine

Module: \`mac_companion/supervisor.py\`.

- SQLite WAL with FULL synchronous mode.
- Private state directory 0700 and database 0600.
- Canonical JSON and SHA-256 payload/checkpoint/evidence/event digests.
- Task backlog with project scope, priority, capability requirements, dependencies, approval flag, and bounded attempt count.
- Deterministic scheduler: priority descending, then creation order and task ID.
- Explicit approval state; tasks requiring approval are not claimable until an external approver approves.
- Builder identity and workspace are recorded on each claim.
- Leases and heartbeats; expired work becomes \`interrupted\`, never silently replayed.
- Checkpoints are accepted only from the current lease owner.
- Builder submits evidence; independent Evaluator must have a different identity and workspace.
- Evaluation pass completes a task; changes requested requeues within the attempt limit; rejection/exhaustion fails.
- Dependency completion unlocks downstream tasks; dependency failure blocks them.
- Append-only event history with per-event SHA-256 integrity checks.
- Cancellation is allowed only before active execution.

## State flow

\`\`\`text
create -> waiting_approval -> approve -> queued -> ready -> running
                                                           |
                                                           v
                                                  awaiting_evaluation
                                                    |       |       |
                                      verdict=passed  |       | verdict=rejected
                                                    v       |       v
                                                completed   |     failed
                                      verdict=changes_requested
                                         | attempts remain
                                         v
                                        ready
                                         |
                                  attempts exhausted
                                         v
                                        failed

running --lease expiry--> interrupted --explicit reconcile--> queued
queued --failed dependency--> blocked
\`\`\`



Evaluation verdicts are not task lifecycle states. The allowed verdicts are `passed`, `changes_requested`, and `rejected`; F003 stores the verdict in the evaluation record/event and separately updates the task lifecycle state. `changes_requested` returns the task to `ready` if attempts remain, or `failed` if exhausted.

The supervisor does not assume exactly-once execution. It preserves task/checkpoint state and requires explicit reconciliation after a lease expires. The next Builder may resume from a verified checkpoint only after the interruption has been reviewed.

## What is not yet connected

- No automatic ChatGPT UI session creation or prompt submission.
- No model inference or API usage; zero OpenAI API token/fee policy remains intact.
- No persistent polling service or LaunchAgent installation.
- No automatic Builder worktree creation or code execution.
- No automatic evaluator provisioning.
- No automatic self-update activation.

The next integration should connect supervisor task creation to Daemon B's durable ChatGPT UI delivery queue and connect task claims to Daemon A's allowlisted capability executor. A task must not be marked complete until independent evaluation passes.

## Tests

\`tests/test_mac_companion_supervisor.py\` covers durable task creation, project scoping, priorities, dependencies, approvals, Builder/workspace binding, checkpoints, heartbeat ownership, expired lease recovery, independent evaluation, retry exhaustion, cancellation, invalid specs, state directory permissions, and event tamper detection.

CI is authoritative only for the exact commit. Passing tests do not mean the supervisor is installed or running on the Mac.


## CI evidence

At commit `e7068b5662dcdf9064440a86e5cab36b6cd4a086`, GitHub Actions run `48432251107` completed successfully:

- Main suite: 201 tests collected; 189 passed and 12 optional-dependency tests skipped.
- MCP contract: passed.
- Updater contract: passed.

Two defects were found and fixed from CI evidence before this passing run: task payload decoding before digest verification, and propagation of failed evaluations to dependent tasks. This is CI evidence only. The supervisor has not yet been installed, run as a persistent service, or connected to B's ChatGPT sender/A's local executor.


## Follow-up hardening and CI

At commit `6c8c59c3d6c5f818d2e8ff7ac2424b8e6a00bd46`, GitHub Actions run `48432458522` passed all three jobs. The main suite collected 203 tests (191 passed, 12 optional-dependency skips). Follow-up hardening validates actor argument types and prevents an interrupted task from being resumed after its maximum attempt count has been exhausted.


## D004 intake integration

`mac_orchestrator/poll_once.py` now imports authenticated, schema-validated D004 manifests into the generic F003 supervisor database (override with `M6_SUPERVISOR_DB`; default is the user's Application Support directory). The mapping preserves repository/branch, ChatGPT UI backend, read-only mode, allowed capability IDs, source commit, manifest digest, runtime/tool-call bounds, objective and acceptance criteria.

Exact duplicate imports are idempotent. Reusing a task ID with changed content is rejected. The existing B SQLite registry is no longer the canonical task store for this poll path; F003 is. This intake still creates no ChatGPT session and sends no prompt. The UI session lifecycle remains a separate pending integration.


At commit `30b08a5c635021970430568452dcd0e69bc55c7a`, GitHub Actions run `48432888782` passed all three jobs. The main suite collected 208 tests (196 passed, 12 optional-dependency skips). This includes five tests for importing D004 tasks into F003 and rejecting changed-content task-ID reuse.


## ChatGPT UI dispatch queue preparation

`mac_orchestrator/chat_dispatch.py` renders a bounded task prompt from a ready F003 task and durably enqueues it on the F002 `chatgpt.ui` transport. It forwards only the declared repository, branch, allowed capability IDs, objective, acceptance criteria, and constraints; it does not forward arbitrary executable payload fields. It explicitly states Chat-only/no-API, read-only scope, no self-approval, and failure handling.

The queue uses a stable hash-derived message ID, so repeating preparation does not create duplicate messages. This module only prepares the message; it does not create a ChatGPT conversation, interact with the composer, or click Send. The actual B UI sender and visible-message acknowledgement/reconciliation remain unimplemented.


At commit `2c0ff0ec911fb6085d02e96cf56e24a43e268949`, GitHub Actions run `48433311963` passed all three jobs. The main suite collected 213 tests (201 passed, 12 optional-dependency skips), including five ChatGPT dispatch-queue preparation tests.


The D004 one-shot inbox poll now has integration tests proving it writes validated tasks into F003, does not create a ChatGPT session, treats an exact repeat as a duplicate, and rejects changed content under an existing task ID.


At commit `7b01ab754ef14b9dd062b6f09066c8ec73bb7e91`, GitHub Actions run `48433527969` passed all three jobs. The main suite collected 216 tests (204 passed, 12 optional-dependency skips), including the D004 inbox-to-F003 supervisor integration tests.


## Mac-owned scheduling and timeout watchdog

Architecture decision (2026-12-10): the Mac owns the authoritative F003 state machine; A and B coordinate through its transactional APIs and the existing F002 delivery ledger. The cloud exchanges declarative tasks and verified event/result receipts, not a shared writable SQLite file. The existing hourly ChatGPT automation is transitional; do not disable it until local scheduling and B's live submission/reconciliation have been verified. Avoid overlapping model work; the local watchdog itself never submits a model request.

The foreground `mac_companion.watchdog` now has an independent scan loop (default 30 seconds, no network or model requests). Each tick expires F003 running leases and F002 sending leases in their original state stores. It never replays a task or resends an ambiguous message. It records a sanitized, atomic local snapshot containing counts, newly expired counts, worker observations, and progress-delay counts. These are two local transactional stores, not an atomic distributed transaction; rerunning a tick is safe after a partial failure.

Default thresholds are 180 seconds for worker observation freshness and 900 seconds for progress stagnation; existing task/message leases keep their own deadlines. A heartbeat is separate from progress: a running task can have a live lease but no recent claim/checkpoint. A stale observation is not proof a process died, especially if a poll blocks on network or the Mac sleeps. No automatic process kill or restart is performed.

A's foreground loop can explicitly opt into the same F003 database via `--supervisor-db` or the local `M6_SUPERVISOR_DB` environment variable. It records polling/idle/degraded/stopped phases; B's one-shot inbox intake now records polling/intake_complete/degraded; intake_complete is not evidence of a live GUI sender. A watchdog snapshot is not a verified cloud acknowledgement. The separate optional publisher below mirrors the sanitized observation.

Local smoke test, from the existing repo checkout:

    python3 -m unittest tests.test_mac_companion_watchdog -v
    python3 -m mac_companion.watchdog --once

Use the same private state directory for both processes. Existing default F003 path is ~/Library/Application Support/M6 EDA Agent/supervisor.sqlite3. F002 defaults to delivery.sqlite3 in that directory; if a different database is configured, use the same M6_DELIVERY_DB in all relevant processes. The state directory must already be private or be created privately by the program. Do not silently chmod shared directories or move existing ledgers.

For a bounded foreground trial, start A with --supervisor-db pointing at the actual F003 DB and run the watchdog with --interval 30 in a separate GUI Terminal. No LaunchAgent is installed. The eventual separate, approved launchd configuration should supervise the Mac services, handle login/sleep/restart, and avoid simultaneous Builder claims. B message sending, session correlation, shared task-level A integration and cloud snapshot synchronization still require implementation and independent review.


### Private cloud status mirror

`python3 -m mac_companion.status_sync` publishes the existing fresh local watchdog snapshot once to the fixed private control repository path `status/mac-runtime.json`. `--interval 300` enables an explicitly started foreground mirror loop. The publisher runs separately from the local timer so GitHub retries cannot block lease expiration. It validates an exact schema (counts, timestamps and fixed enums only), checks private repo and actor identity, rejects stale/conflicting observations, uses the existing blob SHA on updates and verifies the bytes after a single PUT. It does not send prompts, run tasks, write the public repo or modify the task ledger.

The cloud may read this mirror and write task manifests/approved inputs, but must never overwrite the Mac-owned status file. Missing/stale snapshots mean unobserved state, not proof of a dead worker. The mirror is observational and does not implement a distributed lease. Mac and cloud must not both dispatch the same model task. The hourly cloud development automation remains a transitional mechanism until Mac can perform and verify the complete dispatch lifecycle; do not activate competing dispatch loops. No installation or end-to-end Mac test has yet been performed.


## F004 iteration gate

Each Builder attempt must now submit black-box and white-box evidence metadata bound to its exact candidate commit and attempt. Each independent evaluation must provide its own two reports for the same candidate; failures or blockers prevent a passing verdict. A new attempt cannot reuse a previous run reference. See [F004](factory-testing.md) for the schema, migration behavior and the outstanding trusted-runner/provenance boundary. This is a local state-machine guard, not proof of an independently executed evaluation.


### F004 CI evidence producer and verifier

The CI jobs now generate structured test outcomes and upload separate artifacts for each suite and GitHub run attempt. The new read-only CI verifier can derive F003 iteration_tests metadata from authenticated GitHub records and digest-checked ZIP bytes against a locally trusted workflow pin. See [F004](factory-testing.md). This is a prerequisite for replacing the existing metadata-only submission boundary, not an installed Evaluator or a new trust root.


F004 completion now refuses a passing verdict unless Builder and Evaluator reports match separately fetched, freshness-checked CI receipts in the current attempt. Project workflow policy is provisioned locally and immutable through the normal API. See [F004](factory-testing.md); independent identity and real runner deployment are still required.


The optional local_runtime foreground pilot starts existing A, Watchdog and status_sync loops together with explicit local confirmation and a local single-launcher lock. It preserves their existing state databases; B and independent evaluation are not started. It is not persistent launchd supervision. See [Mac Companion](mac-companion-daemon.md).
