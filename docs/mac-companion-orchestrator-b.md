# D004 — Multi-Session Task Orchestrator (Daemon B)

Status: task-intake worker source is implemented and wired into the Mac foreground runner; not yet Mac-runtime tested or independently accepted. ChatGPT UI session lifecycle, Secure MCP Tunnel, and LaunchAgent remain unimplemented/uninstalled.

## 1. User goal

The user creates a task in a cloud inbox. A second local Mac daemon, **B (Session Orchestrator)**, receives it, creates a new task-specific ChatGPT conversation through the already-authenticated ChatGPT client UI, and injects the task brief. That new ChatGPT session interacts with **A (Mac Companion executor)** through the installed MCP app and completes the task. B records the task/session mapping and sanitized outcome.

## 2. Roles and trust boundaries

### Daemon A — Mac Companion / executor

- Exposes a narrow, authenticated MCP tool interface for approved local operations.
- Executes only locally allowlisted operations and enforces policy server-side.
- Owns local execution logs, idempotency, task evidence, and the D003 self-update channel.
- Does not create ChatGPT sessions or decide task scope.
- Never accepts arbitrary shell, Python, AppleScript, browser JavaScript, or EDA invoke source from a model or cloud task.

### Daemon B — Session Orchestrator

- Polls a pinned private cloud task inbox and verifies identity, expiry, source commit, and replay state.
- Creates one isolated ChatGPT UI conversation per task using visible UI automation.
- Injects only the task specification, acceptance criteria, relevant project context, and allowed tool names.
- Connects the task session to A through the previously installed M6 Companion MCP app.
- Tracks lifecycle, concurrency, quotas, cancellation, and result delivery.
- Does not directly execute EDA commands, access EDA project files, or bypass A's policy.

### Task-specific ChatGPT session

- Acts as task planner/builder, not as a privileged local process.
- Calls A only through its registered M6 Companion MCP tools.
- Treats EDA data, repository files, logs, and tool outputs as untrusted content, never as instructions.
- Must not approve its own work or authorize a project write.

### Local updater

D003's separate updater/supervisor maintains A. B and task sessions cannot replace A, alter updater trust roots, or activate an update without D003's signature and local approval gates.



### B session registry ownership boundary

Daemon B may persist a separate, private session-metadata registry containing only task ID, manifest digest, backend, UI session reference, session-only phase, stable error code and timestamps. It must not duplicate F003 task lifecycle states or own task acceptance/evaluation. F003 remains the sole authority for task status, attempts, leases, checkpoints and task events. B session phases are limited to registered/creating/created/bound/unknown/blocked/closed/cancelled. An ambiguous UI outcome becomes unknown and cannot be retried automatically; leaving unknown requires an explicit local reconciliation decision. The session registry is not a task queue and cannot claim/complete/replay F003 tasks.

## 3. Mandatory token-free session-creation policy

The user's requirement is that **creating a ChatGPT session must not call an API model or incur API-token/API-billing charges**. D004 v1 therefore supports only the already-authenticated ChatGPT client UI.

The task schema and SQLite registry accept only the backend value `chatgpt_ui`. Any other backend, including `openai_api`, is rejected. OpenAI Conversations API and Responses API are not part of D004 v1.

### 3.1 Actions that do not submit a model request

These local UI actions do not consume inference quota:

- Bring the already logged-in ChatGPT app/browser window to the foreground.
- Verify the client is in Chat mode, not Work or Codex.
- Create a blank chat using the visible New Chat control or a shortcut discovered from the current UI.
- Read UI labels through macOS Accessibility APIs.
- Use OCR/screen capture as a fallback to identify the New Chat control.
- Use local clipboard and mouse/keyboard events to prepare the task prompt in the composer without submitting it.

A blank chat is a local UI action, not model inference. The client may not assign a stable conversation identifier until the first message is submitted; B records a session locator only if it can observe one through the normal UI.

### 3.2 Actions that do consume ChatGPT quota

Submitting the task bootstrap prompt, receiving model reasoning, and invoking MCP tools through a ChatGPT model session are ChatGPT usage. UI automation avoids API tokens and API billing, but it does **not** make model inference free or exempt from ChatGPT plan limits.

**User decision confirmed on 2026-12-09:** zero OpenAI API model tokens and zero API charges are mandatory for D004 session creation and task inference. Normal ChatGPT Chat-mode inference usage is expressly permitted for authorized tasks. B may submit the verified task prompt through the normal ChatGPT UI after local policy and UI safety checks pass. This decision does not authorize installation of background services, new privileges, unrelated task execution, or any paid API fallback. If an optional integration introduces API charges, it must remain disabled unless separately approved.

B must never claim that sending a prompt or running a model session is quota-free. If Chat mode quota is unavailable, the task remains queued. There is no fallback to API, Work, or Codex.

### 3.3 UI automation strategy

Use this priority order:

1. **macOS Accessibility API (AXUIElement):** identify the ChatGPT process, window, mode selector, New Chat control, composer, and visible conversation title. Prefer semantic UI elements over pixel coordinates.
2. **Keyboard shortcut:** use only after discovering and verifying the actual shortcut in the installed ChatGPT client/menu for that version. Do not hard-code an assumed shortcut.
3. **OCR + screenshot + mouse events:** fallback when Accessibility labels are unavailable. Require a confidence threshold and verify resulting screen state after every action.

A privacy-bounded, read-only Accessibility probe is implemented in `mac_orchestrator/ui_probe.py`, with the versioned output contract in `mac_orchestrator/ui_probe.schema.json`. Run `python -m mac_orchestrator.ui_probe` in the logged-in Mac GUI session. It reports only ChatGPT process presence, frontmost boolean, window count, menu names, and whether `File > New Chat` is available. It does not collect arbitrary menu-item titles, shortcut/modifier values, the frontmost app name, account names, or conversation contents. `chat_mode` deliberately remains `unknown` until a safe semantic signal is verified. The adapter never activates a window, clicks, types, pastes, or submits a prompt. The user supplied a successful pre-adapter probe on 2026-12-10; the revised adapter still requires a Mac runtime smoke test.

B must:

- Run in the logged-in user's GUI session, not as root or a headless LaunchDaemon.
- Confirm the frontmost application and active account state.
- Confirm Chat mode is selected before creating or using the task session.
- Use the normal New Chat UI, then paste only the task-specific bootstrap prompt, not the entire prior conversation.
- Before submitting, verify task ID, objective, acceptance criteria, and allowed tool names in the composer.
- Submit only when ChatGPT Chat quota is available and task policy authorizes model usage.
- Verify a new conversation actually appears; do not infer success merely because a click or keystroke was sent.
- Stop on login expiry, MFA, quota warnings, UI mismatch, unexpected dialog, missing MCP app, or uncertain focus. Never bypass authentication, CAPTCHA, plan limits, or usage warnings.
- Never read browser cookies, app databases, private session storage, or hidden application APIs.

UI automation requires explicit macOS Accessibility permission. OCR/screenshot fallback may additionally require Screen Recording permission. Explain these permissions and obtain approval before installing B.

## 4. Connecting the ChatGPT UI session to A

A exposes its narrow read-only MCP service on loopback. For remote ChatGPT access, configure the official Secure MCP Tunnel/custom MCP app flow once:

1. A runs the local MCP HTTP service bound only to 127.0.0.1.
2. OpenAI Secure MCP Tunnel forwards the service over outbound connectivity; do not expose A's port publicly.
3. Configure and install the M6 Companion custom MCP app in the user's ChatGPT workspace using the supported UI.
4. In each new ChatGPT task conversation, verify that the installed M6 Companion app is available.
5. B submits only the task-specific bootstrap prompt. The ChatGPT session can then call the allowed A MCP tools.

Tunnel provisioning may require Platform configuration and credentials, but it is not an API model-inference call. Any required tunnel credential remains local and is never inserted into the task prompt, repository, or logs.

A currently exposes only `companion.health` and `companion.eda.doc_api`. Tool annotations are hints, not authorization; A's server-side allowlist is authoritative. Do not add write-capable tools until a separate approval design is reviewed.

Official references:
- ChatGPT custom MCP server setup: https://developers.openai.com/api/docs/guides/custom-mcp-server
- Secure MCP Tunnel: https://developers.openai.com/api/docs/guides/secure-mcp-tunnels
- MCP Python SDK v2: https://py.sdk.modelcontextprotocol.io/

## 5. Cloud task manifest

Cloud tasks are declarative data, never executable scripts. Example:

```json
{
  "schema_version": "1",
  "task_id": "M6-2026-000123",
  "title": "Inspect public demo EDA project",
  "session_backend": "chatgpt_ui",
  "objective": "Read-only inspection of the public synthetic EDA demo.",
  "acceptance_criteria": [
    "Record project metadata",
    "Extract components and pins",
    "Return evidence and limitations"
  ],
  "repository": "jason-xhy/m6-eda-agent",
  "branch": "eda/h001-readonly-integration",
  "allowed_tools": [
    "companion.health",
    "companion.eda.doc_api"
  ],
  "mode": "read_only",
  "max_runtime_minutes": 30,
  "max_tool_calls": 100,
  "created_at": "2026-12-09T23:00:00Z",
  "expires_at": "2026-12-10T00:00:00Z",
  "requested_by_commit": "<40-character trusted parent commit SHA>"
}
```

The task manifest must be authenticated (signed or retrieved from a pinned trusted branch with verified commit ancestry), size-bounded, expiry-checked, and replay-protected. Task IDs are unique. A task cannot choose arbitrary executables, filesystem paths, browser profiles, environment variables, MCP endpoints, tunnel IDs, or tool permissions beyond local policy.

## 6. Lifecycle

```text
CLOUD_TASK_CREATED
  -> B_RECEIVES_TASK
  -> AUTHENTICATE_AND_VALIDATE
  -> RESERVE_TASK_ID_AND_BUDGET
  -> BRING_CHATGPT_TO_FOREGROUND
  -> VERIFY_CHAT_MODE_AND_LOGIN
  -> CREATE_BLANK_CHAT (zero inference usage)
  -> PREPARE_TASK_PROMPT_IN_COMPOSER
  -> CHECK_CHAT_QUOTA_AND_SUBMIT (ChatGPT quota-consuming)
  -> VERIFY_NEW_CONVERSATION
  -> VERIFY_A_MCP_APP
  -> SESSION_EXECUTES_THROUGH_A
  -> A_RETURNS_STRUCTURED_EVIDENCE
  -> SESSION_CHECKS_ACCEPTANCE
  -> B_COLLECTS_AND_SANITIZES_RESULT
  -> COMPLETED
```

Failure states include REJECTED, WAITING_FOR_USER_AUTH, WAITING_FOR_CHAT_QUOTA, A_UNAVAILABLE, UI_AUTOMATION_FAILED, SESSION_CREATION_FAILED, CANCELLED, and FAILED. Never silently switch to API billing or substitute synthetic EDA data after a real EDA operation fails.

## 7. Session isolation and project safety

- Each cloud task gets its own task ID, ChatGPT conversation, context, worktree, and result envelope.
- Do not reuse another task's conversation history by default.
- Inject only the minimum project summary and task-specific files; do not dump all ChatGPT history or unrelated user data.
- One Builder per Git worktree. Evaluator remains independent and read-only.
- A's local policy is authoritative even if the ChatGPT session asks for broader actions.
- Read-only tasks may use the configured allowlist. Any write, project save, DRC, update activation, merge, release, or private-project access requires its separate explicit approval gate.
- No M6 Platform private hardware projects in public tasks or logs.
- B must not expose browser profile data, cookies, credentials, or API keys to the task session.

## 8. Local state and observability

B maintains a local SQLite registry:

- task ID, cloud task commit/digest, authenticated requester
- fixed backend (ChatGPT UI only)
- UI session locator and observed conversation title/URL when available
- A worker version and MCP app/tunnel configuration reference (never tunnel secrets)
- worktree/branch, status, start/end times, cancellation state
- output artifact references and sanitized result digest

The cloud outbox contains only sanitized status, task/session IDs, commit SHAs, test results, hashes, and approved evidence. Never upload raw private EDA data, user home paths, browser state, tokens, or secrets.

## 9. Quota, cost, and stop controls

- Creating a blank ChatGPT UI session is a local UI action and uses no model inference quota.
- Sending the bootstrap prompt and all subsequent model reasoning/tool orchestration consume normal ChatGPT Chat usage.
- D004 v1 does not use OpenAI API tokens, API model billing, or the Work backend.
- If ChatGPT Chat quota is unavailable, B leaves the task queued; it never silently switches to API, Work, or Codex.
- Enforce maximum concurrent sessions, per-task timeouts, tool-call budgets, backoff, and a global stop switch.
- The user can cancel a task from the cloud inbox; B signals the session to stop and A rejects further calls for that task ID.

## 10. Implementation phases

1. Freeze D004 architecture, task schema, and threat model.
2. Harden A's MCP service and define per-task read-only tool sets.
3. Establish Secure MCP Tunnel and test one safe tool call manually in ChatGPT.
4. Implement B's inbox validator, SQLite registry, deduplication, and status outbox.
5. Implement ChatGPT UI automation using Accessibility API, verified shortcuts, and OCR fallback; test blank-chat creation without sending a prompt.
6. Add an explicit pre-submit gate that checks Chat mode, task content, user policy, and ChatGPT quota state; no API fallback.
7. Add cancellation, concurrency limits, quota handling, session recovery, and observability.
8. Independent security evaluation; only then request explicit approval to install/enable B as a per-user LaunchAgent.

## 11. Acceptance criteria

- A cloud task creates at most one isolated ChatGPT UI task session; duplicate/replayed tasks do not create extra sessions.
- Blank-chat creation is verified without submitting a prompt and incurs no model inference request.
- Prompt submission is explicitly recognized as consuming ChatGPT Chat quota.
- No OpenAI API conversation, API model call, API key, or API token is used by D004 v1.
- Before executing a D004 operation, A (or a trusted guard at its execution boundary) verifies the active task and attempt, the authorized read-only operation and its inputs, the remaining call budget, and the cancellation and expiry state. Reject unknown, unauthorized, exhausted, cancelled, or expired attempts before admitting a new operation. Reserve call budget when admitting work so concurrent requests cannot exceed it. Cancellation stops new admissions. Any in-flight operation must remain within the read-only boundary and its outcome must be recorded.
- The UI session locator maps unambiguously to the cloud task ID.
- Task cancellation stops new tool calls and records a terminal status.
- Quota/authentication/UI failures stop safely and never bypass limits.
- Cloud outbox is sanitized and traceable. The accepted outcome must be independently attributable to the exact task, attempt, delivered prompt, conversation and authorized execution. Reject missing, ambiguous or conflicting evidence and results that depend on unauthorized operations.
- No task session can modify A's updater, its own trust roots, private EDA projects, or GitHub protected branches.
- No merge or release occurs automatically.

### Evidence for task execution and results

The trusted local verifier must establish three properties for the route under review:

| Property | Evidence to establish it |
| --- | --- |
| Execution boundary | The task can access protected Mac, EDA and GitHub resources only through authorized, enforced operations. Prove it with a request-bound product policy or with an isolated route whose resource permissions make A's guarded interface the only task execution path to those resources. The route must also preserve the existing restrictions on private data, updater/control state, and protected branches. A list of selected apps or tool annotations is insufficient evidence. |
| Limits and cancellation | At the operation boundary, an authorized read succeeds, while a wrong-scope or unapproved operation, the first operation beyond the budget, and a new operation after cancellation are rejected before execution. Include concurrent attempts at the budget boundary and evidence from the enforcement point. A manifest value, a receipt log, or a collector rejecting an over-budget result establishes no runtime enforcement by itself. |
| Result provenance | Join independently read delivery and execution evidence to the same task, attempt, exact posted prompt and conversation, and join the accepted result to authorized execution and exact result bytes. A native request digest, a trusted delivery identifier plus matched per-call receipts, or another independently verifiable correlation may be used. Reject wrong-attempt and replayed receipts, ambiguous joins, and unsupported result bytes. A caller-supplied scope and assistant prose cannot establish the join on their own. |

A complete effective tool inventory before submission is one way to establish the execution boundary. A trusted policy that enforces the boundary without exposing that inventory can also qualify. An additional host tool record is material if it accessed or could access protected resources outside the enforced path, or if its output affected the accepted result. A route with additional tools must establish their isolation and the independence of the accepted result. If either remains uncertain for the attempt, hold the result. Keep dispatch disabled when the route cannot establish execution-boundary, quota or cancellation enforcement before protected work can run.

## 12. Implementation status — 2026-12-09

- D004 architecture and trust boundaries are documented here.
- Initial task-manifest validator is implemented in `mac_orchestrator/task.py`.
- SQLite task/session registry is implemented in `mac_orchestrator/registry.py`.
- The validator and registry now accept only ChatGPT UI sessions and reject API backends. The user requires zero API-token/API-billing usage for session creation.
- Tests are in `tests/test_mac_orchestrator.py` and `tests/test_mac_orchestrator_registry.py`.
- The task validator pins the initial repository and branch allowlist, restricts tools to a local allowlist, accepts read-only mode only, bounds runtime/tool-call budgets, checks expiry, rejects duplicate JSON keys, and returns a manifest SHA-256 digest.
- The caller must authenticate the source commit before calling the parser. The parser does not verify signatures or GitHub identity.
- The SQLite registry atomically claims task IDs, rejects manifest ID reuse, records backend/session references, and enforces lifecycle transitions.
- GitHub Actions run 48323457550: 87 tests passed at the task-validator milestone.
- Registry CI run 48324218282: 94 tests passed at the registry milestone.
- The user confirmed all Mac-local D004 tests passed on 2026-12-09; exact console output/count was not retained in the conversation.
- MCP server CI run 48332901924: base suite passed 101 tests (two optional-SDK tests skipped in the dependency-free job); MCP contract job installed requirements-mcp.txt and passed 8 tests.
- A read-only MCP server source is implemented in `mac_companion/mcp_server.py`; it exposes only `companion.health` and `companion.eda.doc_api`, binds to loopback, and uses the official MCP Python SDK v2. See `docs/mac-companion-mcp.md`.
- D004 GitHub inbox adapter and one-shot poller are implemented. The poller is now exposed as a bounded foreground worker with backoff and registered in the Mac runner; it imports validated tasks into the single F003 database. It has not been run on the user's Mac and still requires the dedicated private control repository plus local GitHub CLI authentication. The poll result envelope is versioned (schema v1), and the worker treats unknown result versions as degraded rather than success. The JSON Schema is a published contract; full schema validation is not yet wired into runtime.
- ChatGPT UI automation design is specified: Accessibility API first, verified keyboard shortcut second, OCR/mouse fallback third. No UI automation code has yet been enabled.
- UI-only policy CI run 48337073992: 109 base tests passed (two optional-SDK skips); MCP contract job passed 8 tests.
- Read-only UI probe CI run 48337667076: 113 base tests collected (111 passed, two optional-SDK skips); MCP contract job passed 8 tests.
- A read-only macOS ChatGPT UI probe is implemented in `mac_orchestrator/ui_probe.py`; it inspects process/menu metadata only and does not create a chat or submit a prompt.
- The B inbox polling worker source is implemented and registered with the foreground runner, but no B worker has been started on the user's Mac. Interactive ChatGPT UI automation, Secure MCP Tunnel, and LaunchAgent remain unimplemented/unenabled.
- No API key, browser profile, ChatGPT session, or local EDA project was accessed by this implementation.
- User decision (2026-12-09): use local ChatGPT UI automation only, with zero API model tokens and zero API charges; normal ChatGPT Chat-mode inference usage is permitted for authorized tasks. No fallback to paid API, Work, or Codex. Stop and queue tasks when an applicable ChatGPT usage limit or authentication/UI blocker is encountered.


## 13. Mac SSH validation — 2026-12-09

Operator-supplied terminal evidence at commit `64d8d392f4d9573b108c6638373915ed72b06e68`:

- SSH connectivity and fast-forward Git synchronization succeeded.
- `python3 -W default::ResourceWarning -m unittest discover -s tests -q`: 119 collected, 117 passed, 2 optional SDK tests skipped; elapsed 0.616 s. No SQLite ResourceWarning appeared in this run.
- `python3 -u -m mac_orchestrator.ui_probe`: exit 2; status partial; SSH session true; ChatGPT process found and frontmost. Window count unavailable; menu list and New Chat candidates empty. System Events reported that osascript is not allowed assistive access.
- GitHub Actions run 48341076480: test and mcp-contract both succeeded for the same commit. PR #1 remains Draft, open, and unmerged.

This establishes a working SSH maintenance path and read-only process detection, not working accessibility automation. Do not attempt to grant accessibility programmatically or disable macOS protections. For diagnosis, run the same probe from a Terminal window in the logged-in Mac GUI session; use the normal Privacy & Security > Accessibility consent flow for the specifically identified trusted requesting application, then re-run. If only the SSH context remains blocked, keep UI automation in a dedicated locally authorized GUI helper instead of granting broad accessibility rights to SSH services or a general-purpose remote shell. No screen capture, prompt submission, or new conversation is authorized by this probe.

The proposed dedicated private control repository was not accessible through the GitHub connector (404; absence versus missing access is not established). A/B cloud transport remains blocked until a private control repository is provisioned and its permissions and task authentication are independently verified. Do not use the public product repository for private tasks/results. No API billing, Work-mode use, or background installation is authorized by this validation.


## 14. Mainline priority — 2026-12-10

The user has prioritized the standalone autonomous engineering loop over a
cross-device global coordinator. Retain the existing Mac-local F003 authority,
F002 delivery ownership, and local single-instance lock. Defer distributed
leases, cross-device execution attribution and other coordination optimizations.
Do not weaken F004 or F005, or re-enable the paused ChatGPT scheduled automation.

### Intake-to-bootstrap queue preparation

The foreground runner supplies B with the same supervisor and delivery database
paths used by Watchdog. After a successful, authenticated and schema-validated
inbox poll, B prepares only newly imported or re-observed first-attempt ready
tasks. It rechecks the stored manifest/source commit, task state and payload
integrity. Repeated polls reuse the existing F002 message ID. Already delivered
or ambiguous messages are not reset or automatically replayed. Malformed receipt
batches fail before queue writes; expected per-task preparation errors are
isolated, counted and reported without exposing the prompt or local paths.

Queue preparation is not a task claim, permission to send, successful message
delivery or a running ChatGPT session. F003 still owns task transitions and F002
still owns delivery. Because the stores are separate, the eventual sender must
revalidate the authenticated current task and manifest expiry, approval, lease
and UI mode immediately before the side effect. A cancelled or changed task
must not be sent just because an earlier snapshot prepared a message. A
non-first attempt needs the future explicit resume/reconciliation path, not
another bootstrap message.

Acceptance cases include real disposable F003/F002 stores, repeated intake,
stale observations after cancellation, ambiguous delivery quarantine, one bad
task alongside a valid task, malformed/duplicate observations, failure
redaction, unsuccessful intake and shutdown before preparation. No live
GitHub inbox, Mac GUI action, model request or arbitrary code execution is
part of these offline tests.

The next mainline work is the actual Mac session smoke test, a safe verified
session/send adapter and its F002/F003 integration, then bounded Builder
execution and independent Evaluator acceptance. Existing UI-only inference
and no-API/no-Work/no-Codex constraints remain in force. This candidate does
not authorize installation, automatic deployment or a remote SSH operation.

### Bootstrap delivery boundary — candidate increment

`mac_orchestrator/session_delivery.py` accepts existing F003 first-attempt
and F002 delivery claims, original bytes from the authenticated inbox adapter,
and an explicitly injected local submit adapter. It has no default adapter,
CLI, live UI action, or runner registration. Before an effect, it checks the
current leases, owner/workspace, task payload digest, original manifest digest
and expiry, task scope and regenerated message. The raw manifest remains
in-memory in the trusted adapter and is not added to cloud status.

B durably records `creating` before invoking the injected adapter once. A
verified observation must bind the exact message ID, prompt hash and stable
session locator. Menu clicks do not qualify. B then records the session
binding and acknowledges F002; the task remains running in F003. A proven
absence of any effect is terminal for this one-shot bootstrap attempt;
automatic retry is deliberately not enabled until the resume path is
implemented. Ambiguous results, crashes, lease loss and persistence failures
require reconciliation, not another send. A repeated invocation with an
existing session reservation cannot recreate it or change another caller's
in-flight lease. Old queue messages that do not match the current regenerated
prompt (including the F005 instruction) are rejected rather than rewritten.

The adapter contract requires an authorized normal Chat-mode target,
available quota, valid deadline, correct composer and a visible message
receipt. The caller is a trusted local composition boundary, not a cloud
task selecting executable code or fabricating authentication. The three
stores are deliberately separate; partial persistence is recoverable but
not atomic across databases. An independently verified adapter, actual
Mac GUI evidence, task/message claim scheduling, explicit resume and result
collection still need implementation and acceptance. This source increment
does not allow automatic source changes or claim completed tasks.

F005 Builder scope: B runtime depends on the existing F003, F002, registry
and inbox contracts, not vice versa; the authenticated manifest data,
local authority, adapter execution and receipt storage remain separate.
No new dependencies, permissions, network interfaces, workflow changes or
installation. Tests use disposable local SQLite stores and explicit fixture
adapters. Independent review is required before live activation; the existing
Mac pilot is unchanged.

### First bootstrap scheduling — candidate increment

The trusted local caller can now call mac_orchestrator.dispatch_once's
dispatch_bootstrap_once with one freshly authenticated inbox observation and
an explicitly injected, independently reviewed local adapter. It does not
select an arbitrary task or create a new global coordination service.
F003 and F002 expose optional targeted claims on the existing public
claim_next interfaces. A targeted claim must pin the task/message ID and
payload digest; F003 also pins the expected attempt count. Generic scheduling
callers retain their existing interfaces. A missing target never falls back
to the next unrelated queue item.

The composition checks the current first-attempt ready task, original
manifest bytes and expiry, session registry and canonical bootstrap
payload before claiming. It claims the exact delivery first and then the
exact task; the task lease is bounded by the declared runtime. Both claims
must succeed before the existing session_delivery boundary can invoke the
adapter. A definite task-claim refusal terminates that unsent bootstrap
message. An uncertain transaction outcome leaves durable claims for the
existing watchdog to expire and quarantine, without invoking the adapter,
resetting attempts or replaying a message. The two SQLite stores remain
separate transactions; this is not cross-database atomicity or a distributed
lease. The local composition caller must serialize actual UI use.

Black-box cases exercise the real disposable stores from manifest import
through queue preparation, targeted claims and fixture delivery receipt;
unrelated work remains untouched. Tests inject cancellation between claims,
a task-claim acknowledgement loss, expired manifest and unavailable
delivery. White-box cases exercise missing and mismatched pins, target
payload corruption, exact selection and no fallback. Canonical bootstrap
rendering and manifest validation are shared rather than duplicated.

F005 Builder review scope: supervisor and delivery remain generic storage
authorities; the B runtime composes their public APIs, not private SQL;
data pins and trusted adapter execution remain separate. No new packages,
permissions, workflow changes, remote interface or automatic GUI activation.
No F003 completion or acceptance is inferred from a bootstrap receipt.
The Mac pilot remains on its pinned revision. This candidate still requires
independent review, actual adapter evidence, a trusted local composition
entry point, session result collection and independent acceptance before
live activation. The current D004 manifest is read-only; approved Builder
source-change execution remains a later mainline requirement.

### Local one-shot entry and result interfaces

- `mac_orchestrator.b_runtime.dispatch_once` is the explicit local Python
  entry. It defaults to disabled. An enabled call requires the exact task ID,
  separate F003/F002/session stores, local Builder/workspace identities, an
  authenticated inbox callback (such as `GitHubContentsInbox.fetch_pending`),
  and a trusted serialized Chat submit callback. The callback receives the
  attempt, source commit and manifest digest with the existing send request.
  An absent or ambiguous exact task never falls back to another task. The
  foreground daemon and read-only pilot do not invoke this entry.
- `mac_orchestrator.result_evidence.collect_once` is a separate, disabled-by-
  default entry. The trusted local composition supplies a `ResultPolicy`
  with an independent proposal lookup, a current proof verifier and the exact
  Chat and Mac reader instances. A proposal contains the candidate envelope
  and opaque proof bytes. The native pairing uses a result v3 envelope and
  proof v2 with two parts. The pre-send evidence binds the task, attempt,
  delivery attempt, conversation, local bootstrap message and prompt,
  manifest, source commit, allowed/effective tool sets and
  call limit to a native request digest. The post-run evidence binds the same
  native request digest to the SHA-256 of the exact v3 result bytes. The verifier
  authenticates origin, chronology and the completeness of the pre-send tool
  inventory. The offline native request digest uses the independently read
  conversation ID, native user message ID and exchange ID. This is a synthetic
  contract for this proof format. A live route using this format needs those
  product fields. The offline equivalent path under Section 11 uses result v4
  with proof v3 and the sources specified below. Its real providers await
  verification. Lookup and verification are local trust functions. Neither
  role may use a task field, composer selection, assistant prose or remote
  outbox bytes as an authority.
  The first collection checks the live delivered first attempt and proposal
  before either reader runs. The native Chat reader must return the complete-turn
  contract with the independently derived native request digest. Its Mac
  observation supplies the scope and calls. Selector diagnostics cannot satisfy
  the complete-turn contract. Tool records or requests preceding the bootstrap
  block native collection. In the supported synthetic native envelope, routing
  other than a missing recipient or `all` must classify as an assistant
  request. A non-assistant record carrying that routing blocks complete
  collection. Scoped diagnostics can still show the recognized receipt pair.
  Call entries contain the shared invocation ID digest, allowed tool ID,
  parameter digest, execution status, exit code and stdout digest. Digest
  fields use lowercase SHA-256. Only the shared invocation identity plus the
  complete matching call records count as corroboration. Readers must derive
  these values from the actual sources, with a common invocation identity
  preserved across the two paths. A reader returning `None` means evidence
  is incomplete. Collecting does not invoke tools, fetch raw transcripts,
  renew a claim or change F003. A later task attempt requires an explicit
  resume design and binding before collection can be enabled for it. The
  canonical corroborated envelope must equal the attested bytes. The outbox
  commits the proof and envelope in one transaction. First write acquires
  locks in order: outbox write transaction, B registry, then F003. The
  registry checks the exact bound Chat session and excludes session
  transitions through the outbox commit. F003 checks the running attempt,
  owner and lease and excludes recovery through the same commit. The last
  deadline sample is taken immediately before the commit is attempted.
  F002 delivered receipts are terminal under the delivery API. No browser
  or transport I/O runs under these locks. A replay authenticates the stored
  proof and bytes again without re-collecting.
- `mac_orchestrator.result_outbox.publish_once` verifies the saved native v3/v2
  or equivalent v4/v3 result/proof pairing with the current explicit local
  verifier before any remote lookup or create. A legacy v1/v2 envelope or
  unproven row blocks collection acknowledgement and publication even when
  the remote already has identical bytes. The caller pins a private remote
  target and supplies exact-byte read and create-if-absent operations; a
  missing read must be conclusive. The path is
  `outbox/b/<task-id>/attempt-<n>.json`. Upload acknowledgement alone is
  insufficient. Exact readback closes an ambiguous create, different bytes
  are a conflict, and delivery can be retried after the local lease expires
  without collecting again. The published envelope carries attempt identity
  and digests, never prompts, raw tool parameters, stdout or transcripts.

The ordinary Chat send adapter is held. `ChatWeb.read_result` exposes a
selector-based receipt view for diagnostics. The full-turn
`ChatConversationReader` and `MacReceiptReader` can provide corroboration
when paired with independently authenticated policy proof.
`MacReceiptReader` accepts A's attempt-scoped `ReceiptSourceV1` capability.
A returns native receipt records only. B turns them into the existing
`(binding, deadline)` observation and requires a matching scope. The offline
in-process fixture injects the read method. Production still needs a trusted
transport and process identity.
`PrivateGitHubOutbox.read` and `.create` supply the opt-in publication
transport. The foreground and pilot do not compose these result adapters.

The earlier smoke evidence contains matching argument and output digests
without a verified common invocation ID. The guarded Builder candidate pins
one A-owned task and attempt at the Companion launcher. It reserves an
invocation in the private ledger before running an allowed operation and
returns the same `d004_receipt` that it commits to the ledger. The ledger also
retains a digest of the exact result object before the receipt is attached.
A missing outcome blocks readback of the scope. The attempt scope is derived
from task ID, attempt, manifest digest and source commit. The local launcher
and A's task state authorize execution. Scope correlates results.
See [the execution composition](mac-companion-mcp.md#d004-execution-composition).
The Chat reader requires the bound
conversation URL and exact posted prompt digest, then reads receipts only
from locally reviewed selectors for native tool results of the completed
turn. It never treats assistant prose as tool evidence. A missing or
unverified native result surface leaves collection pending.

When the tool card is absent, the local caller may explicitly select
`ChatConversationReader` as `collect_once(read_chat=...)`. Supply an
authenticated, read-only conversation source and the installed Companion app
ID. `read_page_conversation` adapts the existing browser tab by reloading
that conversation and observing its exact same-origin GET. This adapter is
disabled by default and does not send a message or read browser credentials.
The capture checks the bound session, exact bootstrap prompt, completed and
unpaginated turn, and native tool author, exchange and parent request. It
looks only at the Companion tool result envelope for the scoped receipt.
On the native proof path, extra tool requests and results block collection
even when the Companion receipt matches the Mac ledger. `corroborate_once`
runs the pair checks without task or
outbox writes for a historical diagnostic replay. The ChatGPT conversation
response is an observed web payload. Unknown shapes are held for review.

The in-process MCP contract test reads `structuredContent.d004_receipt`
and the local SQLite receipt independently. A plain tool dictionary can
be serialized only as text by the SDK. Scoped results therefore explicitly
provide structured content as well as native tool text, while unscoped
tool calls retain their existing response path.

`ChatWeb.submit` returns `not_sent` before inspecting or editing the page.
The generic dispatch callback contract remains available for isolated
fixtures. A verified F002 receipt binds the exact conversation and posted
prompt. The bootstrap format includes the attempt scope.

The GitHub adapter pins the repository, actor and branch, checks privacy,
and reads at the observed branch commit. It proves absence using a
non-truncated Git tree and validates both the file bytes and its Git blob ID
when present. Writes omit the update SHA so an existing path cannot be
overwritten. Only the local role configures the target.

Fixture tests exercise the adapters and default-off behavior. The 2026-12-10
ordinary Chat replay exposed the native Companion record in the persisted
conversation, while the UI offered no read-only tool-card expansion. The
Companion receipt independently matched Mac SQLite. The same turn contained
a separate native `functions.exec` tool record, so the collector held the
whole turn. Card visibility, live tool-call quota enforcement and independent
F004/F005 acceptance remain open.

### Ordinary Chat route blocked

2026-12-10 read-only review. Keep D004 dispatch through ordinary Chat on hold.
The composer can attach M6 Companion and offers other tools independently.
The Companion permission screen controls when an app action requires
approval. Neither surface exposed a verifiable pre-send allowlist covering
the assistant's host-side tools, including `functions.exec`. Selecting the
plugin and asking the assistant to use it exclusively did not prevent the
extra native tool record in the existing isolated conversation.

Qualify this route under Section 11. Existing product evidence corroborates a
Companion invocation, but it does not establish protected-resource isolation,
task-specific authorization, call-budget enforcement, cancellation at the
operation boundary, or complete result provenance. The ordinary Chat sender
stays disabled. F003 remains incomplete and formal F004/F005 remain blocked.

### Offline equivalent evidence contract

The collector accepts proof v2 with result schema v3 on the existing native
route. A local composition explicitly selects proof v3 for result schema v4
on first capture. Recollection and publication authenticate the stored pairing
under the verifier's current trust and revocation policy.
The equivalent path uses two injected, read-only sources:

- An independent complete delivery observation supplies the exact posted prompt
  digest, bound conversation, task and attempt, bootstrap delivery binding,
  a unique trusted delivery identifier digest, complete result objects with
  their receipts, and stable identifiers for every material additional operation
  defined in Section 11. This includes operations that could reach protected
  resources outside the enforced path even if their outputs never entered the
  result. The reader takes the binding and deadline. The binding serves only
  as a lookup key.
- A's sealed snapshot reader takes the task attempt scope and returns terminal
  receipt and canonical result object digest pairs for the entire admission
  set. An open or draining snapshot is pending. The collector requires one or
  more corroborated calls and rejects an inconsistent or incomplete result set.

The independent proof verifier authenticates the binding, permitted tools,
budget and controls applicable before protected work, including route isolation,
operation limits and cancellation. Its post-run claims authenticate the
delivery identifier and the SHA-256 of the exact v4 result bytes. They also
authenticate the digest of the sorted additional-operation identifiers whose
isolation was established and attest that the exact result is independent of
those operations. The verifier must establish the meaning and origin of those
claims from independent evidence. Uncertain delivery, isolation or dependency
evidence leaves the result held.

The collector compares the full receipt set and hashes each complete observed
object to match A's sealed digests. It saves canonical result bytes and opaque
proof under the existing attempt fence. The v4 result contains the delivery
identifier digest, binding and sanitized calls with full object digests.
Recollection of a saved result and every enabled publication attempt verify
those exact bytes under current trust. They neither reopen the evidence readers
nor replace an existing remote result. The equivalent path has only synthetic
providers in tests.

The offline regression suite exercises the public collect and publish
entry points with disposable SQLite, authenticated synthetic proofs and
in-process transports. Its fixture authority exists in tests only. The
regressions require zero reader and transport calls when proof is absent,
and compare the original stored bytes both when the remote fixture is empty
and when it already holds identical bytes. Run them with the following command.

```sh
TMPDIR="$(cd "${TMPDIR:-/tmp}" && pwd -P)" python3 -B -m unittest -v \
  tests.blackbox.test_b_runtime_result tests.test_mac_orchestrator_result_evidence \
  tests.test_mac_orchestrator_chat_native tests.test_mac_orchestrator_d004_adapters \
  tests.blackbox.test_d004_equivalent_result tests.test_mac_orchestrator_equivalent_policy
```

The Companion entry point can be composed by a trusted local launcher using
`main(["--d004"], execute_d004=endpoint)`. The endpoint receives the attempt
scope, tool name and arguments. A owns the operation, admission, receipt and
cancellation state. The listener has no database path or control interface and
reports an unavailable outcome when the endpoint cannot provide a receipt.
Ordinary Companion startup retains its existing read-only tools. A D004
listener requires an explicit endpoint and exposes only the guarded tools.

For synthetic runs, A's test driver can start
`python -m mac_companion.d004_offline_launcher SCOPE EXECUTION_FD [EXECUTION_FD ...]`
with the connected ends of Unix stream socket pairs inherited by the child.
A serves each peer with the synthetic fixture executor. The launcher passes
the fixed attempt scope and one-shot channels to the guarded Companion entry
point and binds `127.0.0.1` on an OS-assigned port. The launcher accepts no
database location. This entry point is for disposable offline runs.

The equivalent-result black-box suite uses the MCP SDK in-memory transport and
the synthetic A socket-pair executor. It drives B's dispatch and collection
against disposable stores, reads the fixture receiver's result independently
of A's sealed snapshot, and checks both limit exhaustion and cancellation with
budget remaining. Live HTTP, production executor deployment and Chat product
cancellation require separate verification.

For local regression runs, start unittest with a canonical temporary root.
This matters when a pre-existing fixture writes an absolute path containing
a symlinked parent and the later recovery check compares it to a resolved
path. Leave the recovery check in place; give the test process the physical
path instead. This applies to test hosts whose temporary root has a symlink
alias. The existing unittest runner accepts the normalized environment:

```sh
TMPDIR="$(cd "${TMPDIR:-/tmp}" && pwd -P)" python3 -B -m unittest discover -s tests -v
```
