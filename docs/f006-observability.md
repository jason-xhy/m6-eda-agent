# F006 — Factory Control Tower：任务状态可观测平台

Status: F006.1 architecture contract, F006.2 local read-only export (`f006_export/`), and local loopback-only read-only projection & mobile-first dashboard (`f006_tower/`) are implemented. No cloud service, public URL, persistent LaunchAgent, or notification transport is deployed by this document (§14 remains unauthorized without separate approval).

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
| F003 supervisor | Mac-local SQLite task backlog and lifecycle; task attempts, dependencies, approvals, leases, checkpoints, evidence and append-only event history with SHA-256 integrity checks. | Sole authority for task lifecycle. No cloud process may edit its database. The read-only export interface in §4.4 is a requirement for a later phase. |
| F002 delivery | Separate durable SQLite delivery ledger; pending, sending, delivered, retry_wait, failed and unknown states; ambiguous sends are reconciled rather than blindly resent. | Sole authority for delivery state. It is not the task lifecycle and must not be collapsed into it. A read-only projection is still required. |
| Watchdog | Foreground local scan loop; observes F003/F002 leases and worker phases; writes a sanitized atomic snapshot. Its tick also runs expiry recovery in F003 and F002. It does not kill/restart processes or replay tasks. | Worker freshness and task progress are separate observations. The current snapshot is not a distributed lease or proof of remote acknowledgement. |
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
| Builder contract checks and F005 self-review | Builder | Bind Builder evidence to the candidate and attempt and label it Builder. |
| Independent contract checks, F005 review and Evaluator verdict | Independent Evaluator | Bind separately authored evidence to the same candidate and attempt and show provenance and verification state. |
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

### 4.4 Read-only source interface (proposed)

Source-owner adapters expose `read_page(scope, cursor, limit)` for F003 and F002 and
`read_snapshot(scope)` for Watchdog. Scope is an authorized project/stream, the
cursor is an opaque source-owned continuation bound to that scope and stream,
and the limit is a positive row bound capped at 100. A page returns projected
records and the cursor through the last scanned source position, including
positions filtered by policy, with an explicit end-of-page indication. Snapshot
returns the latest committed observation for the registered source session.
Each operation returns data (including a valid empty result), `unobserved`
(no committed observation in a healthy source), or `unavailable` with a bounded
error category (missing, busy, denied, corrupt or unsupported source). Failed
reads carry no new cursor or counts. A successful empty page is distinct from
an absent database. Adapter results are source-specific data, not authority to
write, recover or trigger a producer.

F003 and F002 must use their own versioned read projections with consistent
read transactions, explicit columns and SQLite URI `mode=ro`. Use query-only
connections and read-only filesystem access to the source directory and files.
Keep WAL semantics for live sources. If the database or its sidecars cannot be
read without creating or changing source files, return unavailable. Never use
`immutable=1` on a live database, or retry with a writable connection. Source
schema details stay inside source-owner adapters. Existing supervisor
`get_task`, `list_tasks`, `task_events`, `runtime_summary` and delivery
`get_delivery`, `delivery_summary` use write-capable connection setup and
are out of bounds. Watchdog reads use the committed publication described
below and validate its bytes and source identity. Do not call
`watchdog.tick`, recovery, snapshot regeneration or status publication on read.

Keep legacy Watchdog v1 on `runtime-status.json` and its existing
`status/mac-runtime.json` mirror with the exact v1 fields and existing
publisher. Publish the F006 Watchdog v2 manifest and snapshots separately,
under the Watchdog owner's private state directory. The legacy synchronizer
continues consuming v1 on both paths during coexistence. F006 reads v2 only
for current observations. Legacy snapshots have no session proof and may
appear as authorized history. Any retirement of the v1 paths requires a
separate consumer migration.

The Watchdog owner publishes a durable authenticated manifest binding
device, publication identity, allowed scopes, a new session ID on each
restart, and a strictly increasing session epoch for that device/source.
The manifest has an explicit no-scan marker at session start. For each
committed scan it names the positive scan generation, the immutable v2
snapshot and its digest. Stage the complete snapshot before atomically
replacing the manifest. Only the replacement commits the scan. Keep the
named snapshot readable to readers of that manifest, or fail the read
without changing their cursor. Each snapshot binds the same device, session
and generation and contains the source scan time and scope-bound data.

Read one committed manifest and verify its authorization and identity.
A valid no-scan marker yields unobserved even when no snapshot file exists,
an earlier session's file remains, or an uncommitted file has been staged.
Missing, corrupt or denied manifest reads are unavailable. Under a committed
scan reference, missing, corrupt, denied or mismatched bytes are unavailable.
A failure contributes no new observation or cursor. For each authorized
export stream, use
(device, session, generation, projected record key) as the observation
identity and compare canonical source projection bytes before assigning any
adapter timestamps. Equal bytes under that identity are a replay. Differing
bytes under that identity or a generation rollback within a session are source
conflicts and must preserve the last good observation and cursor.

Legacy counts cover the device's backing stores as a whole. Display them only
in an explicitly authorized device-wide view. A project view requires
owner-projected project counts and worker membership validated for that
project. Withhold totals or records lacking that scope binding.

Source sequence in §6 is an export stream counter, independent of a source
cursor. It starts at 1 for each registered stream. Persist the validated
event(s), allocated sequence(s) and next cursor in one F006-owned transaction.
Policy-filtered inputs consume no export sequence. A failed read or failed
transaction leaves the cursor and sequence allocation unchanged. A repeat of
the same committed Watchdog observation does not allocate another event.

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

- Canonical freshness: `fresh`, `stale`, `unobserved`, `unavailable` (see §7); preserve the source's raw freshness value (the current mirror uses values such as `recent` and `unknown`) alongside the normalized value.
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

### 6.1 Validation and canonical bytes

The proposed v1 envelope below lists every required key. Unknown keys at any
depth, duplicate keys (including escape-equivalent keys), unknown event types,
and unsupported versions are rejected before persistence. Every accepted
string is ASCII and must satisfy its field grammar or enum. Reject floats,
exponents, negative integers and booleans. For integer fields accept decimal
JSON integers from 1 through 9007199254740991, with zero permitted only
for the pre-claim lifecycle case in §6.2. Reject a BOM, invalid UTF-8,
trailing JSON values and ingress bodies over 16384 bytes.

Canonical form is UTF-8 JSON with object keys sorted recursively by ASCII byte
order, arrays in input order, no whitespace or final newline, and integers in
decimal with no leading zero. Emit the validated ASCII field values literally
between double quotes (the field grammars admit neither quote, backslash nor
control characters). Input JSON escape spelling and insignificant whitespace
do not affect identity. No Unicode normalization or coercion is applied.
Canonical payload size is at most 1024 bytes and canonical envelope size at
most 4096 bytes. Digests are SHA-256 over the specified canonical bytes,
encoded as 64 lowercase hex characters.

```json
{
  "schema_version": "1",
  "event_id": "evt-001",
  "event_type": "task.stage_changed",
  "source": {
    "system": "F003",
    "component": "supervisor",
    "device_id": "device-001"
  },
  "source_stream_id": "stream-001",
  "source_sequence": 123,
  "occurred_at": "2026-12-10T01:20:00Z",
  "observed_at": "2026-12-10T01:20:02Z",
  "project_id": "project-001",
  "task_id": "task-001",
  "attempt": 1,
  "candidate_commit": null,
  "payload": {
    "previous_stage": "requirements",
    "stage": "design"
  },
  "payload_sha256": "9e71e99d6b047f1221bf7e3fdb028ac63581cf602a11273ccda8746de117bbe9",
  "visibility": "owner_private",
  "evidence_refs": []
}
```

- `schema_version` and `visibility` are exactly `1` (string) and `owner_private`.
- IDs and stage codes have full-match grammar `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`.
  ID grammar is necessary but insufficient. ID values come from trusted
  registration or opaque source mappings. Stage codes come from the approved
  project dictionary. Validate scope and the producer registration separately.
- `source` has exactly the three keys shown. `system` / `component` pairs
  are `F003/supervisor`, `F002/delivery`, and `Watchdog/watchdog`.
- `source_sequence` and non-null `attempt` use the integer rules above.
  `occurred_at` and `observed_at` are valid UTC Gregorian date/times using
  exactly `YYYY-MM-DDTHH:MM:SSZ` (years 0001–9999, seconds 00–59).
  `occurred_at` is the source event or committed observation timestamp.
  For Watchdog it is the source scan time, including the legacy snapshot's
  source-side `observed_at` when reading authorized history. Envelope
  `observed_at` is the adapter's first successful collection time. The
  receiver records its receipt time separately. Replay preserves the original
  timestamps. Clock skew does not rewrite times.
- `candidate_commit` is null or exactly 40 lowercase hexadecimal digits.
  `evidence_refs` contains 0–8 distinct opaque IDs in ascending ASCII order.
  Each ID must resolve through an owner-authorized immutable evidence index in
  the same project to a verified digest and identity. No paths, URLs, signed
  links or report bodies are embedded. Evidence links are resolved under a
  separate access check.
- A current gate association additionally requires the exact verified
  (project, task, positive attempt, immutable candidate commit, role, gate
  kind) of the target §5.5 gate and its required provenance. A v1 event
  supplies context only. Gate role and kind come from the trusted gate request
  and verified evidence record. An authorized same-project reference for a
  different subject can appear only with its actual subject as a historical
  or related link. It cannot satisfy, replace or increment a current gate.
  Suppress inaccessible references at lookup. At ingress reject references
  that fail the same-project identity and authorization requirements above.
- `payload_sha256` covers exactly the canonical `payload`.
  The full envelope digest covers **all** keys shown, including
  `payload_sha256`. It is stored as receipt/index metadata outside the envelope.

### 6.2 Closed initial v1 event types

All listed payload keys are required and the list for each event is exhaustive.
Other events (including review verdict or notification events) need a reviewed
schema revision before publication. Evidence adapters can supply their own
verified read-model records under §4.2 without pretending to be v1 producers.

| Type | Source system | Scope fields | Payload keys and values |
|---|---|---|---|
| `task.stage_changed` | F003 | Task ID and attempt required, candidate nullable | `previous_stage` and `stage`, both approved stage codes |
| `task.lifecycle_observed` | F003 | Task ID and attempt required. Use the committed F003 attempt count, including zero before the first claim. Candidate must be null at zero, otherwise nullable. | `state`, one of §5.1 lifecycle values |
| `delivery.state_observed` | F002 | Task ID and attempt both present or both null, candidate null | `message_id` (opaque registered ID), `state` (one of §5.4) |
| `worker.observed` | Watchdog | Task ID, attempt and candidate null, evidence refs empty | `worker_id` (registered ID), `phase` (`polling`, `idle`, `degraded`, `stopped`, `intake_complete`, `unobserved`), `raw_freshness` (`recent`, `stale`, `unknown`, `clock_anomaly`), `heartbeat_at` (UTC grammar above or null) |

### 6.3 Event identity and ordering

Only lifecycle observations can carry zero, and only with a committed F003
state reachable before the first claim. A projection of such a record must
encode zero even when the task was blocked or cancelled before claiming.
Once claimed, preserve the positive committed count through later lifecycle
states. A pre-claim lifecycle observation cannot satisfy an attempt-bound gate.

`event_id` is globally unique and immutable. Authenticate and validate before
checking indexes. With the same ID, every canonical envelope byte must match
the accepted record for an idempotent replay. If payload matches but a source,
scope, timestamp, sequence or evidence reference changed, that is still a
conflict. Same registered stream and sequence with a different event ID is
also a conflict. The stream registration pins system, component, device and
the set of eligible scopes. Watchdog streams additionally pin the session as
specified below.
Do not compare counters across streams. Conflicts retain the accepted event
and record only a safe error category and approved correlation metadata.
An internal receiver authorized for the complete registered stream detects
missing positions before project filtering. It retains valid out-of-order
events and tracks missing positions until filled under §11. If complete
stream authorization is unavailable, pause stream-level gap processing and
report it unavailable to authorized stream operators. Project-only views
receive authorized events in stream order through opaque, scope-bound
pagination, with global position numbers, watermarks, gap metadata and
out-of-scope event identities withheld. Project-only views neither infer
gaps nor request backfill. Never let a late observation rewind a newer
projection. A correction uses a new ID and sequence, with the corrected value.

### 6.4 Trusted Watchdog session propagation

Use the verified local manifest to export a separate, versioned session
registration over authenticated F006 publication, including before the first
scan. It binds device, source, publisher, session ID, epoch, and authorized
stream IDs and scopes. Each session receives new stream IDs and its own
sequences starting at 1. The unchanged v1 worker event derives its session
from that immutable stream binding. Only the authorized registration path
can advance the receiver's active epoch. Require verified source and scope
bindings, treat exact repeats as idempotent, and reject a different binding
at the same epoch or an older registration as an active-state update.

The cloud registration receiver owns the accepted registration history and
the current acceptance checkpoint per device/source. The checkpoint binds
that key, the active epoch and a digest of the complete accepted registration
history through that epoch, including immutable stream and scope bindings.
Persist the history and advance the checkpoint at the acceptance boundary
before acknowledging registration. Serialize acceptance for that key and
do not expose a new active epoch until the checkpoint is committed. Store the
checkpoint in a recovery authority that survives rollback of the registration
and projection backup. Reads of that authority must establish the latest
committed checkpoint, including commits whose acknowledgement was lost.
A checkpoint copied into the same backup cannot establish that boundary.

The publisher waits for that acknowledgement
before sending observations on a newly registered stream. Reject reuse of an
existing stream ID with a new binding. Ingest cannot accept an observation
for an unknown registration. A retained and authorized
old stream may ingest delayed events for history and gap repair, with no
effect on the active epoch or live projection. On rebuild, verify the
restored history and bindings against the authoritative checkpoint before
replaying observations. Recover any missing accepted records from verified
F006 retention. Before serving current state, verify that the recovered
history, bindings and active epoch match the checkpoint and fence publication
against concurrent acceptance, so a checkpoint advance requires rechecking.
If the authority is unavailable, its currentness or integrity is uncertain,
or recovery cannot match the checkpoint, report the affected current
projection unavailable and exclude it from live totals until verified
reconciliation. An older verified scan may remain available through authorized
historical reads. Enforce current authorization on historical reads and backfill.

Fixed payload bytes for the example above are
`{"previous_stage":"requirements","stage":"design"}`. Its full digest is
`c32b504822eda281ad941da5cf580bbe9700854de1d24d9812b7346d3fce71b2`.

| Vector | Change relative to the JSON example | Expected |
|---|---|---|
| V1-01 | Original example with valid source/scope registration | Accept once |
| V1-02 | Reverse object key order at every depth and remove formatting | Same canonical bytes, idempotent replay |
| V1-03 | Change `observed_at` to `2026-12-10T01:20:03Z` | ID conflict with same payload digest |
| V1-04 | Change `event_id` to `evt-002` | Stream-position conflict |
| V1-05 | Change `payload.stage` to approved code `review` and keep old digest | Digest mismatch |
| V1-06 | Add `payload.summary` with a raw prompt | Schema rejection before outbox |
| V1-07 | Repeat `schema_version` in input JSON | Duplicate key rejection |
| V1-08 | Change `schema_version` to `2` | Unsupported version |
| V1-09 | Replay V1-01 using an unapproved project or evidence scope | Authorization rejection before deduplication |
| V1-10 | Change `project_id` to another approved project in the registered stream | ID conflict with same payload digest |

## 7. Freshness, progress and outage semantics

Use explicit freshness labels for every source and every panel:

- `fresh`: source observation is within its configured freshness threshold.
- `stale`: source observation age is at or above the threshold, or negative with a skew flag.
- `unobserved`: no valid observation exists for the current source/session.
- `unavailable`: the collector or query failed and has reported that failure.

The existing Watchdog design uses 180 seconds as a worker-observation freshness threshold and 900 seconds as a progress-stagnation threshold. These are current pilot defaults, not universal constants. F006 should display the configured threshold and allow project policy to select different values without allowing configuration to weaken safety gates.

Rules:

- Heartbeat freshness and task progress are different signals.
- A worker can be fresh while a task has no progress; a worker can be stale while a task has a valid recent checkpoint.
- A Mac sleep, network outage, blocked poll or failed cloud publish can make a mirror stale without proving the Mac process died.
- Never auto-kill/restart a process, expire a task lease, replay a task, or resend an ambiguous message from the dashboard.
- Show the last successful sync, latest source observation, sync delay and
  scoped error category separately. Show missing sequence ranges only to
  authorized full-stream operators under §6.3.
- For a healthy source with a valid observation, compute elapsed time using
  that observation's source `occurred_at` and the read model's UTC clock. Age from
  zero up to the configured threshold exclusive is fresh. Age at or above it is
  stale. A negative age is stale with a clock-skew flag. A healthy source
  without a valid current-session observation is unobserved. An explicitly
  failed latest read is unavailable regardless of cached data. Show the
  retained last-known value with its original source “as of” time and compute
  its own age/freshness from that timestamp, even when the read is unavailable.
  Use adapter collection and receiver receipt timestamps for collection and
  transport diagnostics. A silent mirror keeps aging from the source timestamp
  without implying an explicit read failure. Use cache only for the same authorized scope, and
  exclude unobserved, unavailable and stale values from live totals.
- Worker heartbeat freshness uses `heartbeat_at`, with the same age rule.
  The legacy Watchdog snapshot provides a scan timestamp and raw worker
  freshness but omits per-worker heartbeat timestamps. With a null heartbeat,
  preserve the phase and raw value as of the scan. Display raw `stale` as stale,
  raw `clock_anomaly` as stale with a skew flag, and raw `recent` or
  `unknown` as unobserved for live heartbeat freshness. The latest read
  failure still takes precedence. Never substitute scan, collection or receipt
  time for the heartbeat.
- Cloud Watchdog currentness is relative to the latest verified session
  registration the receiver has accepted, subject to the rebuild verification
  in §6.4. Display its sync time separately
  from the source scan time. Before a newer registration reaches the
  receiver, the old authorized observation remains an as-of observation and
  ages from its original source time. After acceptance of the newer
  registration, report unobserved until its first verified observation,
  subject to the explicit read-failure rule. Earlier-session values remain
  historical and do not contribute to live totals.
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
- Cloud sync freshness and telemetry gaps within the viewer's authorized
  operating scope under §6.3.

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

- Before any outbox write, temporary spill, failure record or cursor commit,
  project only allowed fields and approved values. Strip free text, raw
  source payloads, prompts, private design data, secrets, local paths and raw
  evidence locators. Reject an event whose required value cannot safely be
  mapped. Then validate scope and schema, canonicalize and digest the sanitized
  envelope. Store only that envelope and safe metadata. Rejections and
  quarantines record a bounded category and approved correlation data without
  retaining rejected bytes. The same rules apply to publisher retries and logs.
  The publisher only reads already-validated outbox records and verifies them
  before sending.
- Use stable event IDs, per-stream cursors and bounded retry for definite transport failures.
- A timeout after a possible cloud acceptance is ambiguous: read back by event ID and verify the full envelope digest before retrying. An exact receipt confirms acceptance, a conflicting receipt stops retry, and an authoritative absence permits a bounded retry of the original bytes. A failed or ambiguous lookup leaves the send pending reconciliation.
- Duplicate exact events are idempotent. A differing envelope under the same ID is quarantined as specified in §6.3.
- Do not use the dashboard to resolve F002 `unknown`; the actual F002 reconciliation workflow owns that transition.
- On Mac restart, resume from the durable cursor/outbox, not from the last UI refresh.
- On cloud rebuild, establish coverage of the authoritative Watchdog
  acceptance checkpoint under §6.4, replay retained events/snapshots and
  verify source digests. Do not write
  rebuilt state back to Mac.
- The Mac F006 export owner retains original canonical envelopes and full
  digests indexed by authorized scope, stream and sequence in its durable
  journal. Commit these atomically with sequence allocation and the source
  cursor. Send acknowledgement may remove pending work but does not remove a
  retained original within the declared retention window.
- On sequence gaps, use a separately authorized, bounded read from that F006
  journal by stream and inclusive sequence range, open only to a repair
  principal with access to the complete registered stream. Verify the
  principal's current authorization before lookup, including all registered
  scopes. A partial-scope request returns a generic denial with no range
  information. Verify current scope again on ingest and replay original
  bytes and digests through normal ingest.
  Clear each position only after
  verification and acceptance. If the owner cannot supply a verified
  original, retain the unresolved gap and record a bounded reason (for
  example expired, unavailable or integrity conflict). Upstream projections
  cannot reconstruct allocated positions, event IDs or first collection
  times. The backfill read cannot trigger producer work or allocate events.
- If the Mac is offline, the dashboard remains available with last-known snapshots and the freshness or failure state defined in §7.

## 12. Implementation phases

Each phase is a separate F003 iteration with a declared candidate commit, attempt and acceptance criteria.

### F006.1 — Architecture and contracts (this document)

Deliver a reviewed, project-agnostic architecture, source-of-truth matrix, state semantics, event schema, privacy boundary, Dotmail boundary, threat assumptions, implementation plan and black-box/white-box/F005 acceptance cases.

Not complete until independent Evaluator reviews the same candidate and all applicable gates pass.

### F006.2 — Local read-only event export

Design and implement read-only interfaces over F003, F002 and Watchdog observations. Add schema validation, stable IDs/cursors, redaction, atomic local outbox and no-write-to-source tests. No network service or persistent installation in this phase.

The offline F003 composition uses `OwnedLedger(source_path, authority)` with
an owner-selected authority outside the source recovery directory. Use
`f006_supervisor_owner.enroll` explicitly on an authorized baseline. Pass the
same bound ledger to the existing Supervisor mutation entry points and to
`record_stage`. Give `LocalSupervisorExport` that ledger and a separate
journal path. Its `collect` entry point uses the current external checkpoint
for each owner-authorized lifecycle or stage registration. Legacy callers may
continue to use plain paths for their unenrolled ledgers.

Each enrolled write stages an external predecessor and candidate before
committing the F003 transaction. The candidate includes a new commit identity,
including for writes that leave the exported projection unchanged. While
confirmation is unresolved, export and new writes are unavailable. A restarted
owner calls `f006_supervisor_owner.reconcile` with the same bound ledger.
Reconciliation accepts only the exact recorded predecessor or candidate.
An older restored source, including a same-inode image, must be refused when
its checkpoint matches neither permitted outcome. The authority must retain
its state independently of source restores. Owner identity, policy and recovery
storage are deployment decisions outside this offline composition.

### F006.3 — Private cloud projection

Only after explicit hosting/identity approval: implement authenticated ingest, deduplication, per-source ordering, gap tracking, rebuildable read model, owner-only read API, retention and audit. Reuse the private control repository only if its security and operational constraints are explicitly accepted; it is currently an interim status mirror, not a production database/API.

### F006.4 — Mobile-first dashboard

Build responsive overview, project/task detail, worker/transport, quality evidence and timeline views. Enforce server-side owner/project authorization. Make freshness and provenance visible on every panel.

### F006.5 — Optional notifications

Add a notification policy and adapter only after the user chooses channels and cadence. Dotmail remains a Dot-mediated assistant channel, not direct machine transport. Email delivery/receipt must not be inferred from “sent” alone.

### F006.6 — Reliability and operational acceptance

Run fault injection for Mac offline/sleep, network outage, duplicate/reordered events, sequence gaps, corrupted digests, stale source clocks, cloud rebuild, expired auth, missing CI artifacts, unknown delivery, and retention. Conduct independent security and F005 architecture review before any persistent deployment.

## 13. Acceptance contract

### F006.1 document evidence

Builder runs offline contract checks against the exact candidate: read the
document as a consumer and exercise §6 vectors, lifecycle/delivery separation,
the §7 threshold and unavailable/unobserved rules, and the proposed reader
and privacy failure outcomes. For white-box document checks verify the JSON
example, canonical bytes/digests, schema closure, links, consistency across
sections and agreement with the existing call paths. The Builder owns these
reports and its F005 self-review under the current repository policy.

An independently authorized Evaluator owns separate black-box, white-box and
F005 reports from a separate read-only snapshot. Bind both roles to the same
immutable candidate and attempt, and record identities, session/workspace,
policy revision, results and coverage gaps, raw evidence references, digest
and time. Record delegated authority and any shared account/UID where used.
The trusted Supervisor verifies provenance and formal F004/F005 gates.
Historic CI and document vector checks do not establish the new candidate's
trusted CI runs, independent sign-off or deployed behavior.

### Future implementation black-box cases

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
10. Same event ID with changed payload or changed envelope metadata is quarantined.
11. Out-of-order events do not fabricate progress. A missing position remains
    visible to authorized full-stream operators until verified replay.
12. Unknown schema version fails closed.
13. Private project, raw prompt, secret and absolute path are not exposed to an unauthorized viewer.
14. Browser assets contain no GitHub credential or write-capable API.
15. With no update from a silent Mac, the last-known observation ages to stale
    at the threshold. An explicit read failure shows unavailable, with cache
    age and freshness separately displayed. Neither triggers task replay.
16. Dotmail unavailable does not affect dashboard or task execution.

### Future implementation white-box cases

At minimum:
- Schema/version validation, canonical digest, event ID uniqueness and per-stream sequence fencing.
- Idempotent ingest and atomic projection updates under concurrent duplicate delivery.
- Transactional cursor/outbox recovery after crash before send, after remote acceptance, and before local acknowledgement.
- Conflicting event digest, malformed payload, size limits, invalid timestamps and clock skew.
- Project/owner authorization on every API route and evidence lookup.
- Redaction allowlists and tests for path, prompt, token and private-design leakage.
- No write path from dashboard/API to F003, F002, Mac process control or EDA operations.
- Against fixture copies with expired task/send leases, reads preserve business
  state, file bytes, inode/mode and DB/sidecar inventory. Absent DB/snapshot
  creates no artifacts or zero counts. Check the authenticated Watchdog
  no-scan marker before interpreting an absent snapshot. Busy, denied, corrupt and missing
  sources preserve prior cursor and cached timestamps and report unavailable.
  Include a healthy populated and healthy empty source, plus a WAL read
  containing committed data. Spy on the legacy connection/recovery/tick
  entry points and verify zero calls. Check failed F006-owned commits cannot
  advance the source cursor or allocate a persistent sequence.
- Inject private paths, prompts, tokens and raw evidence references. Inspect
  outbox, its sidecars, temporary files, rejected-record metadata and logs
  before any network send, including with an authorized dashboard viewer.
  Approved opaque evidence references must survive and still require scope
  authorization on lookup.
- Retention, deletion, backup and rebuild behaviour.
- Rebuild from a complete epoch 2 history with no epoch 2 scan and expect
  unobserved. Rebuild the same epoch 1 backup against authoritative
  checkpoints for epoch 1 and epoch 2. With epoch 1 expect the original
  as-of value with unchanged observation time. With epoch 2 and its
  accepted tail missing, expect unavailable and no live contribution.
  Repeat with the checkpoint authority unreadable and with a checkpoint
  advance before publication.
- Adapter contract tests proving Core does not import vendor/project-specific implementations.
- Exercise pre-claim and claimed lifecycle projections with real F003 fixture
  data. Reject zero for stage and delivery events and reject fabricated
  positive counts or candidate commits before claim.
- Exercise late first collection and receiver delay, an explicit read failure
  with a 179-second cache, and silence at 180 seconds.
- Verify exact gate subjects and authorized historical links, including same
  task with a different attempt, candidate, role or gate kind.
- Read an old-session snapshot after a registered restart, a first new scan,
  an identical repeat and a conflicting observation. Check project views
  withhold legacy device-wide counts.
- Read the legacy v1 file and historical remote mirror using the existing
  consumer during v2 coexistence. Exercise a healthy no-scan manifest with
  absent, old or staged snapshot files, and a committed manifest with a
  missing or mismatched snapshot. Include an absent or unauthenticated
  manifest. Verify no source writes on those reads.
- Check cloud state before and after a verified restart registration arrives,
  including an early event on an unknown stream, an unauthorized registration,
  an epoch collision, a delayed old event, and a rebuild from registration
  history. Verify the first new scan and original source timestamps.
- Recover a range from retained F006 originals, preserving IDs, timestamps
  and digests. Test expired, inaccessible and conflicting originals and keep
  unresolved positions visible without consulting the upstream projection.
- Ingest A:1 and A:3 on a stream also registered for B. The full receiver
  detects position 2, a project A reader sees only its two records with
  no shared gap metadata, and only the full-stream repair principal can
  retrieve B:2. After replay the receiver clears the gap and the A view
  keeps the same records. Exercise revoked full-stream repair access.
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
