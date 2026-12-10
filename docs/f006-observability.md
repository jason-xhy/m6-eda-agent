# F006 — Factory Control Tower：任务状态可观测平台

Status: architecture and requirements contract only. No dashboard, cloud service, event collector, API, notification integration, or persistent deployment is implemented by this document.

Owner of authoritative execution state: Mac-local F003 supervisor.
Primary audience: the project owner, using iPhone, Mac, or web.
Scope: project-agnostic Factory Core capability; M6 EDA is the first pilot.

## 1. Goal

Provide one authenticated, mobile-first, read-only view where the user can inspect:

- What each project and task is doing, which stage it is in, and what changed most recently.
- Task lifecycle, attempt, Builder, workspace, candidate commit, dependencies, approvals, and blockers.
- Daemon A, Daemon B, Watchdog and other registered workers' last observations and phases.
- F002 message delivery states, including ambiguous/unknown delivery.
- F004 black-box and white-box evidence, F005 architecture review, integration/fault-injection results, and independent Evaluator decisions.
- Source timestamps, freshness, provenance, evidence links, and gaps in observation.
- Whether the system needs a human approval or a local Mac action.

The platform must answer both **what is known** and **what is not known**. Missing telemetry is shown as unknown or stale, never silently interpreted as success, failure, or zero work.

## 2. Non-goals and safety boundary

F006 is an observability/read-model capability, not another scheduler or execution agent.

It must not:

- Become a second task-state authority or write directly into F003/F002 databases.
- Claim that a process is alive merely because an old heartbeat exists, or claim that a task is progressing because a worker is polling.
- Retry, replay, claim, cancel, approve, reconcile, or execute a task/message.
- Expose remote shell, Python, arbitrary MCP invocation, EDA mutation, GitHub write, or updater activation through the dashboard.
- Put GitHub PATs, cookies, private project data, raw prompts, unrestricted logs, or long-lived secrets in browser code or status snapshots.
- Treat green CI as independent Evaluator approval, or treat CI contract tests as real Mac/EDA acceptance.
- Automatically add a cloud host, OAuth application, public endpoint, LaunchAgent, persistent daemon, new permission, or paid service. Each such deployment decision requires a separate user-approved plan.

Dashboard actions in the first release are navigation, filtering, refresh, and opening evidence only.

## 3. Existing implementation facts and gaps

The design reuses the following existing components; the listed limitations are part of the contract.

| Component | Existing responsibility | F006 integration boundary / current gap |
|---|---|---|
| F003 supervisor | Mac-local SQLite task backlog and lifecycle; task attempts, dependencies, approvals, leases, checkpoints, evidence and append-only event history with SHA-256 integrity checks. | Sole authority for task lifecycle. No cloud process may edit its database. A read-only local exporter/API is still to be designed and implemented. |
| F002 delivery | Separate durable SQLite delivery ledger; pending, sending, delivered, retry_wait, failed and unknown states; ambiguous sends are reconciled rather than blindly resent. | Sole authority for delivery state. It is not the task lifecycle and must not be collapsed into it. A read-only projection is still required. |
| Watchdog | Foreground local scan loop; observes F003/F002 leases and worker phases; writes a sanitized atomic snapshot. It does not kill/restart processes or replay tasks. | Worker freshness and task progress are separate observations. The current snapshot is not a distributed lease or proof of remote acknowledgement. |
| status_sync | Publishes the sanitized local watchdog snapshot to the fixed private control-repository path `status/mac-runtime.json`; validates schema and identity, rejects stale/conflicting updates, and reads back the written bytes. Can be run once or as an explicitly started foreground loop. | Interim snapshot transport only. It is not a general event stream, query API, dashboard backend, or two-way database. Cloud must never overwrite the Mac-owned status file. |
| Daemon A / B | A has a bounded allowlisted local executor and inbox poller. B has task intake/dispatch preparation and UI-session orchestration work in progress. | A/B observations must be source-labelled. B's intake/polling phase is not proof that a ChatGPT UI message was sent or acknowledged. |
| GitHub Actions / F004 | Separate black-box and white-box CI jobs emit report artifacts; a read-only verifier can validate runs/artifacts against a locally pinned workflow. | CI run/job/artifact metadata is evidence, not proof of Evaluator identity or isolation. Builder and Evaluator evidence must remain distinct. |
| F005 | Requires per-iteration separation, layering, decoupling, trust-boundary and maintainability review alongside black-box and white-box tests. | A design rule is not an executed architecture review. F006 must show report provenance and missing/blocked review explicitly. |

Relevant implementation contracts:
- [F002 — Reliable Messaging](reliable-messaging.md)
- [F003 — Autonomous Development Supervisor](autonomous-development-supervisor.md)
- [Mac Companion Daemon](mac-companion-daemon.md)
- [Mac Companion Daemon Security Design](mac-companion-daemon-design.md)
- [F004 — Factory Testing](factory-testing.md)
- [Factory Core Product Charter](factory-core-charter.md)
- [F005 per-iteration rules](../AGENTS.md)

## 4. Architecture and ownership

### 4.1 Logical data flow

```mermaid
flowchart TD
  subgraph Mac["Mac：权威本地状态"]
    F3["F003 task/event store"]
    F2["F002 delivery ledger"]
    WD["Watchdog observations"]
    COL["Read-only local collector"]
    F3 --> COL
    F2 --> COL
    WD --> COL
    COL --> ENV["Normalized event envelope"]
    ENV --> OUT["Privacy / schema / digest"]
    OUT --> Q["Durable local outbox / cursor"]
  end
  Q -->|"authenticated bounded publish"| CLOUD["Private cloud read model"]
  CI["GitHub Actions / verified F004 receipts"] --> PROOF["Provenance-aware evidence adapters"]
  EV["Independent F005 / Evaluator reports"] --> PROOF
  PROOF --> CLOUD
  CLOUD --> API["Authenticated read API"]
  API --> UI["Mobile-first dashboard：iPhone / Mac / Web"]
```

The diagram is logical, not a claim that these collectors, APIs, or services already exist.

### 4.2 Single-writer and ownership rules

| Data | Authoritative owner / writer | F006 behaviour |
|---|---|---|
| Task lifecycle, attempts, dependencies, approvals, checkpoints | F003 on Mac | Read-only projection. |
| Message delivery and send attempts | F002 on Mac | Read-only projection. |
| Worker observations and watchdog snapshot | Local Watchdog / registered worker reporters | Read-only projection with observed-at timestamp. |
| Cloud mirror publication | Mac status publisher | Publish sanitized data only; cloud cannot author or edit the source snapshot. |
| CI run, job and artifact facts | GitHub Actions | Fetch/read and retain source URLs/IDs/digests. |
| Verified CI evidence envelope | Trusted local F004 verifier under a reviewer-pinned workflow policy | Display as verified only when verification receipt is available. |
| F005 architecture review and Evaluator verdict | Independent reviewer/Evaluator | Display the role, candidate, attempt, report and verification state; never infer. |
| Dashboard current-state projection | F006 projection service | Derived, rebuildable read model; never an authority for execution. |
| Dotmail messages | Dotmail/Dot interaction | Optional human-facing notification/summarization only; not a machine event source or transport. |

A single source may publish several event types, but it cannot write another source's state. The cloud projection can be deleted and rebuilt from retained source events/snapshots without changing Mac execution state.

### 4.3 Separation and layering

Keep the existing Factory Core separation:

1. **Capability:** allowlisted readers/publishers and evidence adapters.
2. **Data:** event envelopes, snapshots, evidence references and projections.
3. **Policy:** visibility, authentication, retention, permissions, freshness and verification rules.
4. **Configuration:** selects enabled projects, adapters, endpoints and refresh cadence; it cannot grant capabilities or expand permissions.

Keep the broader layers separate:

- **Factory Core:** project-agnostic task/event contracts, projection rules and query semantics.
- **Agent Runtime:** Mac collectors, outbox, worker observations and transport.
- **Capability Adapters:** F003/F002/Watchdog/GitHub/CI/Evaluator/Dot integrations.
- **Project Applications:** project-specific stage labels, milestones, metadata and acceptance gates.

Core must not import EDA, EasyEDA, macOS GUI, GitHub SDK, Dotmail or a particular hosting vendor. Adapters depend on stable versioned contracts. Project-specific names and milestones are data/configuration, not branches in Core logic.

## 5. Canonical state model

Do not flatten all status into a single `status` field. Maintain at least these independent dimensions.

### 5.1 Task lifecycle

Use the F003 lifecycle as the source of truth. Current documented states include:

- `waiting_approval`
- `queued`
- `ready`
- `running`
- `awaiting_evaluation`
- `interrupted`
- `blocked`
- `completed`
- `failed`
- `cancelled`

Evaluation verdicts are a separate dimension, not task lifecycle states: `passed`, `changes_requested`, and `rejected`. In the current F003 implementation, `passed` moves the task to `completed`; `changes_requested` returns it to `ready` while attempts remain (otherwise `failed`); `rejected` moves it to `failed`. The dashboard must display both the evaluation verdict and resulting lifecycle state without conflating them.

The UI may add presentation labels, but must preserve the source state and must not invent a transition. `completed` means the authoritative F003 evaluation transition completed; it is not inferred from a green workflow or all visible checkboxes.

### 5.2 Stage and milestone progress

Stage is a separate, project-configurable dimension, e.g. `requirements`, `design`, `implementation`, `blackbox`, `whitebox`, `architecture_review`, `evaluation`, `real_environment_validation`.

- A stage label does not change F003 lifecycle.
- Milestones must be declared in the task acceptance criteria before work starts.
- Show completed/total milestones and the evidence for each.
- Show a percentage only when the milestone set and weights are predeclared and stable for that attempt. Otherwise show the current stage and counts; do not ask an LLM to guess a percentage.
- A stage can be blocked while the task lifecycle remains `running` or `awaiting_evaluation`; show both.

### 5.3 Worker health

Represent observation freshness separately from reported phase.

- Canonical freshness: `fresh`, `stale`, `unobserved`; preserve the source's raw freshness value (the current mirror uses values such as `recent` and `unknown`) alongside the normalized value.
- Phase: source-reported values such as `polling`, `idle`, `degraded`, `stopped`, `intake_complete`, or `unobserved`.
- Include last heartbeat/observation time, last progress time, source and clock.
- `idle` is not failure. `intake_complete` is not proof of a live GUI sender.
- `unobserved` means no reliable observation was received; it does not mean stopped.

### 5.4 Message delivery

Preserve F002 states independently: `pending`, `sending`, `delivered`, `retry_wait`, `failed`, `unknown`.

- `unknown` is a first-class state for ambiguous sends and expired in-flight leases.
- Do not convert `unknown` to `failed` or `pending` without an explicit F002 reconciliation result.
- A successful GitHub result publication is not proof that a ChatGPT UI message was delivered.
- A click, process exit code, or transport timeout is not a delivery receipt.

### 5.5 Quality gates and evidence

Each gate is a separate record, keyed by project, task, attempt, candidate commit, role and gate kind.

Gate kinds include:
- Builder black-box
- Builder white-box
- Builder F005 architecture review
- Evaluator black-box
- Evaluator white-box
- Evaluator F005 architecture review
- CI provenance verification
- Integration / fault injection / regression
- Real Mac / EDA acceptance
- Security review and human approval where required

Each record includes `passed`, `failed`, `blocked`, or justified `not_applicable`; reviewer identity/role; exact candidate and attempt; run/report references; digest; timestamps; skipped tests and reasons; coverage; and source-verification state.

A missing report is `missing`/blocked, not passed. A CI run cannot stand in for independent Evaluator identity. A design document cannot stand in for a performed architecture review. A simulation cannot stand in for real Mac/EDA evidence.

## 6. Versioned event envelope

All event producers use a versioned, bounded, declarative schema. The initial contract is:

```json
{
  "schema_version": "1",
  "event_id": "globally-unique-id",
  "event_type": "task.stage_changed",
  "source": {
    "system": "F003",
    "component": "supervisor",
    "device_id": "registered-mac-id"
  },
  "source_stream_id": "f003-event-stream",
  "source_sequence": 123,
  "occurred_at": "2026-12-10T01:20:00Z",
  "observed_at": "2026-12-10T01:20:02Z",
  "project_id": "m6-eda-agent",
  "task_id": "F006-OBSERVABILITY-001",
  "attempt": 1,
  "candidate_commit": null,
  "payload": {
    "previous_stage": "requirements",
    "stage": "architecture_design",
    "summary": "Architecture contract drafted"
  },
  "payload_sha256": "sha256-of-canonical-payload",
  "visibility": "owner_private",
  "evidence_refs": []
}
```

This is a proposed schema, not an existing F003/F002 wire format. It must be versioned and reviewed before implementation.

Contract requirements:

- `event_id` is immutable and unique. Retries reuse the same ID and exact payload; changed payload under an existing ID is rejected/quarantined.
- `source_stream_id + source_sequence` identifies ordering within one producer stream. Sequences are not compared across different producers.
- `occurred_at` is source event time; `observed_at` is collector/receiver observation time. Preserve both to expose clock skew and delayed delivery.
- Events are append-only. Corrections are new compensating events that reference the prior event; never silently rewrite history.
- Consumers are idempotent. Duplicate event delivery must not duplicate a timeline item or increment progress twice.
- Out-of-order events are retained and reconciled using source sequence and source-specific rules. A sequence gap is visible as a telemetry gap, not filled by inference.
- Unknown schema versions fail closed into a quarantined/unsupported state; do not discard silently.
- Canonicalization, digest algorithm, maximum payload size, allowed event types and field allowlists are specified in the schema version.
- Event summaries are short and sanitized. Raw stdout/stderr, prompt text, private design data, local absolute paths, credentials and cookies are excluded.
- Evidence references identify immutable GitHub run/artifact/commit or a local verified digest; they do not embed private raw evidence in the dashboard event.

Initial event taxonomy (not exhaustive):
- `task.created`, `task.approved`, `task.claimed`, `task.stage_changed`, `task.checkpointed`, `task.evidence_submitted`, `task.evaluation_started`, `task.evaluation_result`, `task.completed`, `task.failed`, `task.blocked`, `task.interrupted`, `task.reconciled`, `task.cancelled`
- `worker.observed`, `worker.phase_changed`, `worker.heartbeat`
- `delivery.enqueued`, `delivery.claimed`, `delivery.acknowledged`, `delivery.retry_wait`, `delivery.unknown`, `delivery.failed`, `delivery.reconciled`
- `quality_gate.started`, `quality_gate.result`, `evidence.verified`, `evidence.rejected`
- `sync.started`, `sync.completed`, `sync.delayed`, `sync.conflict`

## 7. Freshness, progress and outage semantics

Use explicit freshness labels for every source and every panel:

- `fresh`: source observation is within its configured freshness threshold.
- `stale`: a source was previously observed but its latest observation exceeds that threshold.
- `unobserved`: no valid observation exists for the current source/session.
- `unavailable`: the collector or query failed and has reported that failure.

The existing Watchdog design uses 180 seconds as a worker-observation freshness threshold and 900 seconds as a progress-stagnation threshold. These are current pilot defaults, not universal constants. F006 should display the configured threshold and allow project policy to select different values without allowing configuration to weaken safety gates.

Rules:

- Heartbeat freshness and task progress are different signals.
- A worker can be fresh while a task has no progress; a worker can be stale while a task has a valid recent checkpoint.
- A Mac sleep, network outage, blocked poll or failed cloud publish can make a mirror stale without proving the Mac process died.
- Never auto-kill/restart a process, expire a task lease, replay a task, or resend an ambiguous message from the dashboard.
- Show the last successful sync, latest source observation, sync delay, missing sequence ranges and error category separately.
- When no new data arrives, retain the last known state with a visible “as of” time and stale indicator. Never present old data as live.
- If clocks differ, preserve source timestamps and observed timestamps; flag suspicious skew rather than rewriting source times.

## 8. Dashboard information architecture

### 8.1 Global overview

Show:
- Projects and their latest verified update time.
- Task counts by F003 lifecycle state.
- Tasks waiting for approval/evaluation, blocked, interrupted or failed.
- Active/recent workers with phase, freshness and last observation.
- F002 message counts by delivery state, including unknown.
- Quality gate roll-up with missing/blocked gates visible.
- Cloud sync freshness and telemetry gaps.

Counts must be derived from the current read model and carry an “as of” timestamp. Do not count stale/unobserved data as current.

### 8.2 Project view

Show project repository/branch allowlist, latest candidate commit, tasks by state, current milestones, recent events, project-specific stage dictionary, and outstanding approvals/blockers. Do not expose private M6 Platform projects or unrelated repositories.

### 8.3 Task detail

Show task objective and acceptance criteria, F003 lifecycle, stage/milestones, attempt, dependencies, Builder identity/workspace, candidate commit, last checkpoint/progress, active blockers, message delivery correlation, and the full event timeline.

### 8.4 Worker and transport view

Show A/B/Watchdog and registered adapters separately. For each, show last observation, reported phase, freshness, last error category, and whether the observation came from Mac or cloud. For F002 show message ID, attempt, destination class, state, receipt source and reconciliation status; never expose raw prompt content.

### 8.5 Quality and evidence view

Show Builder and Evaluator as separate columns. Each gate opens its exact candidate, attempt, workflow/run/job/artifact or review record. Display passed/failed/skipped/blocked counts from verified reports only. A report-shaped JSON object without trusted provenance is unverified, not green.

### 8.6 Event timeline and search

Provide filters by project, task, attempt, worker, event type, time range, candidate commit and gate. Timeline ordering uses source sequence within each source stream and event/observed timestamps across streams. Preserve the original source ordering metadata.

## 9. Cloud read model and access security

The cloud component is a read-only projection, not a shared writable SQLite database.

- Mac publishes a bounded, sanitized event/snapshot stream to an authenticated endpoint or approved private transport.
- Cloud validates schema, source identity, event digest, sequence, idempotency and allowed project/branch scope before updating projections.
- Cloud never sends task commands back through the observability channel.
- Browser/iOS clients authenticate as the owner and call a read-only API. No GitHub PAT, refresh token or private repository credential is embedded in JavaScript, a PWA bundle, query string, or local storage.
- Any GitHub App/OAuth integration must use a server-side least-privilege installation and a separate approval/review. Do not assume a private GitHub repository can safely be exposed through a static page or a browser token.
- TLS, session expiry, CSRF protection where cookie sessions are used, rate limiting, audit logging, schema validation, output encoding, and access checks are required before deployment.
- Only owner-authorized projects are visible. A project allowlist is enforced on the server, not merely hidden in the UI.
- Data minimization: publish counts, stable IDs, phase, safe summaries, timestamps and digests. Exclude private EDA data, file contents, absolute home paths, usernames where unnecessary, raw logs, prompt bodies, secrets and unrelated personal data.
- Retention is policy-driven. Current snapshots can be compacted; append-only event/evidence records retain provenance and a documented retention/deletion policy. Do not claim “immutable forever” without storage enforcement and backup policy.
- Dashboard endpoints are GET/read-only in the first release. No write API is implemented for task transitions or approvals.

Hosting, domain, identity provider, database, public exposure and backup design remain undecided until a threat model and cost review are approved by the user.

## 10. Dotmail and notification design

The user has provisioned a Dotmail address for the Dot. The actual address is intentionally excluded from this public repository; it is the Dot's own address, not the user's personal inbox.

The current OpenAI Help Center guide, [Set up and use your dot’s email](https://help.openai.com/en/articles/20001732-set-up-and-use-your-dots-email), documents that:
- The owner can email the Dot from the email address on the ChatGPT account that owns it, forward a thread/attachment, or CC the Dot on a conversation.
- Giving a Dot an email address does not give it access to the owner's entire Gmail/Outlook inbox.
- A Dot can email its owner first with an update on a task it was given in ChatGPT; it cannot start a new email to an unrelated third party from its own address.
- The Dot may reply to recipients explicitly included by the owner in To/Cc, subject to the product's review behaviour.

Integration constraints:

- Do not treat the Dot's address as the user's notification destination; it is the Dot's inbound address.
- Do not treat Dotmail as SMTP, IMAP, a generic webhook, a machine-readable event bus, or a documented public API. No such F006 integration contract is established here.
- Do not send machine-generated task events to Dotmail from Mac or cloud and expect them to be ingested as owner-authorized instructions.
- Do not connect the user's personal mailbox or request mailbox credentials as a workaround.
- In a future opt-in workflow, the user may ask the Dot in ChatGPT to summarize an authorized F006 snapshot and email the owner. The Dot can only summarize data it can legitimately access or that the owner supplies; a GitHub/private status connector must not be assumed.
- A notification adapter must be optional and downstream of the F006 read model. Dashboard correctness and task execution must not depend on Dotmail availability.
- Before enabling proactive emails, define allowed event classes, frequency/digest rules, privacy content, recipient policy and how the owner can pause/disable notifications. No automated email dispatch is implemented by this document.

## 11. Delivery, reconciliation and recovery

- Persist local events/outbox records before network publication.
- Use stable event IDs, per-stream cursors and bounded retry for definite transport failures.
- A timeout after a possible cloud acceptance is ambiguous: read back by exact event ID/digest before retrying.
- Duplicate exact events are idempotent. Same ID with different digest is quarantined.
- Do not use the dashboard to resolve F002 `unknown`; the actual F002 reconciliation workflow owns that transition.
- On Mac restart, resume from the durable cursor/outbox, not from the last UI refresh.
- On cloud rebuild, replay retained events/snapshots and verify source digests. Do not write rebuilt state back to Mac.
- On sequence gaps, preserve the gap marker and request a source-side bounded backfill through a separately authorized read operation. Never fabricate missing events.
- If the Mac is offline, the dashboard remains available with last-known snapshots and explicit stale state.

## 12. Implementation phases

Each phase is a separate F003 iteration with a declared candidate commit, attempt and acceptance criteria.

### F006.1 — Architecture and contracts (this document)

Deliver a reviewed, project-agnostic architecture, source-of-truth matrix, state semantics, event schema, privacy boundary, Dotmail boundary, threat assumptions, implementation plan and black-box/white-box/F005 acceptance cases.

Not complete until independent Evaluator reviews the same candidate and all applicable gates pass.

### F006.2 — Local read-only event export

Design and implement read-only interfaces over F003, F002 and Watchdog observations. Add schema validation, stable IDs/cursors, redaction, atomic local outbox and no-write-to-source tests. No network service or persistent installation in this phase.

### F006.3 — Private cloud projection

Only after explicit hosting/identity approval: implement authenticated ingest, deduplication, per-source ordering, gap tracking, rebuildable read model, owner-only read API, retention and audit. Reuse the private control repository only if its security and operational constraints are explicitly accepted; it is currently an interim status mirror, not a production database/API.

### F006.4 — Mobile-first dashboard

Build responsive overview, project/task detail, worker/transport, quality evidence and timeline views. Enforce server-side owner/project authorization. Make freshness and provenance visible on every panel.

### F006.5 — Optional notifications

Add a notification policy and adapter only after the user chooses channels and cadence. Dotmail remains a Dot-mediated assistant channel, not direct machine transport. Email delivery/receipt must not be inferred from “sent” alone.

### F006.6 — Reliability and operational acceptance

Run fault injection for Mac offline/sleep, network outage, duplicate/reordered events, sequence gaps, corrupted digests, stale source clocks, cloud rebuild, expired auth, missing CI artifacts, unknown delivery, and retention. Conduct independent security and F005 architecture review before any persistent deployment.

## 13. Acceptance contract

### Black-box cases

At minimum:
1. Fresh task, worker, delivery and gate sources render independently.
2. Missing B heartbeat displays unobserved, not stopped or failed.
3. A fresh idle worker is shown as idle, not busy or failed.
4. Stale snapshots show their last-observed time and do not appear live.
5. A task with a running lifecycle and blocked stage displays both dimensions.
6. F002 unknown delivery remains unknown until source reconciliation.
7. CI green without independent Evaluator evidence does not show task acceptance.
8. Missing F005 report blocks quality roll-up.
9. Duplicate exact event does not duplicate timeline/counts.
10. Same event ID with changed digest is quarantined.
11. Out-of-order event and sequence gap remain visible and do not fabricate progress.
12. Unknown schema version fails closed.
13. Private project, raw prompt, secret and absolute path are not exposed to an unauthorized viewer.
14. Browser assets contain no GitHub credential or write-capable API.
15. Mac offline leaves last-known state marked stale and does not trigger task replay.
16. Dotmail unavailable does not affect dashboard or task execution.

### White-box cases

At minimum:
- Schema/version validation, canonical digest, event ID uniqueness and per-stream sequence fencing.
- Idempotent ingest and atomic projection updates under concurrent duplicate delivery.
- Transactional cursor/outbox recovery after crash before send, after remote acceptance, and before local acknowledgement.
- Conflicting event digest, malformed payload, size limits, invalid timestamps and clock skew.
- Project/owner authorization on every API route and evidence lookup.
- Redaction allowlists and tests for path, prompt, token and private-design leakage.
- No write path from dashboard/API to F003, F002, Mac process control or EDA operations.
- Retention, deletion, backup and rebuild behaviour.
- Adapter contract tests proving Core does not import vendor/project-specific implementations.
- Failure isolation: notification and cloud outage cannot block F003/F002/Watchdog local work.

### F005 architecture review

Independently verify:
- Single-writer boundaries for F003, F002, Watchdog, GitHub evidence and F006 projection.
- Core / Runtime / Adapter / Application dependency direction and absence of cycles.
- Capability / Data / Policy / Configuration separation.
- No browser-held secrets, arbitrary remote execution or privilege expansion through configuration.
- Dotmail is optional and not coupled as a transport dependency.
- Cloud read model is rebuildable and cannot mutate Mac state.
- No hidden dependency on M6 EDA-specific assumptions in generic Core.

### Completion rule

F006.1–F006.6 each require fresh Builder black-box, white-box and F005 evidence plus independent Evaluator review of the same immutable candidate and attempt. Additional integration, fault-injection, security and real-Mac acceptance apply when relevant. Missing, failed, blocked, stale, unverified or identity-conflicting evidence blocks completion and dependent work. A passing CI workflow alone is not independent acceptance.

## 14. Deployment and approval boundary

This document authorizes design and offline implementation planning only. It does not authorize:
- a cloud hosting account, public URL, custom domain or paid infrastructure;
- GitHub App/OAuth installation, broader repository permissions or browser credentials;
- new LaunchAgents, background services, persistent polling, or Mac security/permission changes;
- a direct Dotmail or personal mailbox integration;
- remote task controls, approvals, shell/EDA actions or changes to F003/F002 authority.

Before any of these, present the exact data flow, permissions, cost, retention, threat model, rollback and user-visible effect for explicit approval.

## 15. Decision log

- 2026-12-10: User requested a task-status observability platform accessible at any time from mobile and desktop.
- 2026-12-10: Adopt Mac-local F003 as the only task lifecycle authority; keep F002 delivery, worker observations, quality gates and cloud projection independent.
- 2026-12-10: Add Dotmail as a possible future Dot-mediated notification/summarization channel only; no direct mail protocol/API integration is assumed.
- Current status: architecture contract drafted. No event collector, API, cloud projection, dashboard or notification automation has been deployed.
