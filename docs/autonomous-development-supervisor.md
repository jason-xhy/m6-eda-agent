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
                                      ^                    |
                                      |                    v
                                  changes_requested <- awaiting_evaluation
                                                           |
                                      passed -> completed <-+
                                      rejected/exhausted -> failed

running --lease expiry--> interrupted --explicit reconcile--> queued
queued --failed dependency--> blocked
\`\`\`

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
