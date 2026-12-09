# D004 — Multi-Session Task Orchestrator (Daemon B)

Status: architecture proposal. No daemon B, browser automation, API conversation creation, tunnel, or background service has been implemented or installed.

## 1. User goal

The user can create a task in the cloud. A second local Mac daemon, **B (Session Orchestrator)**, receives it and creates a task-specific AI session. That session interacts with the existing **A (Mac Companion executor)** and completes the task. B records the session and task outcome in the cloud.

This is a separate capability from D003 self-update. D003 maintains the Companion worker; D004 creates and manages task-scoped AI sessions.

## 2. Roles and trust boundaries

### Daemon A — Mac Companion / executor

- Exposes a narrow, authenticated MCP tool interface for approved local operations.
- Executes only allowlisted operations and enforces policy locally.
- Owns local execution logs, idempotency, task evidence, and the D003 update channel.
- Does not create ChatGPT sessions or decide task scope.
- Never accepts arbitrary shell, Python, AppleScript, browser JavaScript, or EDA invoke source from a model or cloud task.

### Daemon B — Session Orchestrator

- Polls a pinned cloud task inbox and verifies task authenticity, expiry, and replay state.
- Creates one isolated AI session per task.
- Injects only the task specification, relevant project context, and allowed tool list.
- Connects the session to A through the approved MCP integration.
- Tracks session lifecycle, concurrency, quotas, cancellation, and result delivery.
- Does not directly execute EDA commands, access project files, or bypass A's policy.

### Task-specific AI session

- Acts as the task planner/builder, not as a privileged local process.
- Calls A only through its registered MCP tools.
- Treats all EDA data, repository files, logs, and tool outputs as untrusted content, not instructions.
- Must not approve its own work or authorize a project write.

### Local updater

D003's separate updater/supervisor remains responsible for A's self-update. B and task sessions cannot replace A, alter updater trust roots, or activate an update without the D003 approval and signature gates.

## 3. Mandatory session-creation policy: ChatGPT UI only

The user requires that creating a ChatGPT task session must not use API model tokens or API billing. Daemon B therefore uses the already-authenticated ChatGPT client through visible local UI automation only.

**Prohibited in D004 v1:**
- OpenAI Conversations API or Responses API for task-session creation or model inference.
- API keys, API bearer tokens, API credits, API model calls, or automatic fallback to an API backend.
- Undocumented/private ChatGPT endpoints, browser-cookie extraction, session-token extraction, internal web-app APIs, or direct database manipulation.

The task schema accepts only the value "chatgpt_ui". Any other backend, including "openai_api", is rejected by the validator and registry.

### 3.1 What is genuinely zero-usage

These local UI actions do not submit a model request and therefore do not consume ChatGPT inference quota:

- Bring the already logged-in ChatGPT app/browser window to the foreground.
- Verify that the client is in Chat mode, not Work or Codex.
- Create a blank chat using the visible New Chat control or a shortcut discovered from the current UI.
- Read UI labels through macOS Accessibility APIs.
- Use OCR/screen capture as a fallback to identify the New Chat control.
- Use local clipboard and mouse/keyboard events to prepare the task prompt in the composer without submitting it.

Creating a blank conversation is a local UI action, not a model inference. The client may not assign a stable conversation ID until the first message is submitted; B must record a session locator only if it can observe one through the normal UI.

### 3.2 What still consumes ChatGPT quota

Submitting the task bootstrap prompt, receiving model reasoning, and invoking MCP tools through a ChatGPT model session are ChatGPT usage. UI automation avoids API tokens and API billing, but it does not make model inference free or exempt from ChatGPT plan limits.

If the user's requirement means zero ChatGPT usage quota for the entire task, a ChatGPT-powered task session cannot satisfy it: a model cannot reason or call tools without an inference request. In that stricter case B may create a blank chat at zero inference cost, but must leave the task queued and not submit it. A separate deterministic/local agent could execute non-AI operations, but it would not be a ChatGPT task session.

B must never claim that sending a prompt or running a model session is quota-free.

### 3.3 UI automation strategy

Use this priority order:

1. **macOS Accessibility API (AXUIElement)** to identify the ChatGPT process, window, mode selector, New Chat control, composer, and visible conversation title. Prefer semantic UI elements over pixel coordinates.
2. **Keyboard shortcut** only after discovering and verifying the actual shortcut in the installed ChatGPT client/menu for that version. Do not hard-code an assumed shortcut.
3. **OCR + screenshot + mouse events** as a fallback when Accessibility labels are unavailable. Require a confidence threshold and verify the resulting screen state after every action.

For the ChatGPT Mac app and browser, B must:

- Run in the logged-in user's GUI session, not as root or a headless LaunchDaemon.
- Confirm the frontmost application and active account state.
- Confirm Chat mode is selected before creating or using the task session.
- Use the normal New Chat UI, then paste only the task-specific bootstrap prompt (not the entire prior conversation).
- Before submitting, verify task ID, objective, acceptance criteria, and allowed tool names in the composer.
- Submit only when ChatGPT quota is available and the task policy authorizes model usage.
- Verify that a new conversation actually appears; do not infer success merely because a click or keystroke was sent.
- Stop safely on login expiry, MFA, quota warnings, UI mismatch, unexpected dialog, missing MCP app, or uncertain focus. Never bypass authentication, CAPTCHAs, plan limits, or usage warnings.
- Avoid reading browser cookies, app databases, private session storage, or hidden application APIs.

UI automation requires the user to grant macOS Accessibility permission. OCR/screenshot fallback may additionally require Screen Recording permission. These permissions must be explained and explicitly approved before installation.

## 4. Connecting the ChatGPT UI session to A

A exposes its narrow read-only MCP service on loopback. For remote ChatGPT access, configure the official Secure MCP Tunnel/custom MCP app flow once:

1. A runs the local MCP HTTP service bound only to 127.0.0.1.
2. OpenAI Secure MCP Tunnel forwards the service over outbound connectivity; do not expose A's port publicly.
3. Configure and install the M6 Companion custom MCP app in the user's ChatGPT workspace using the supported UI.
4. In each new ChatGPT task conversation, verify that the installed M6 Companion app is available.
5. B sends only the task-specific bootstrap prompt. The ChatGPT session can then call the allowed A MCP tools.

Tunnel provisioning may require Platform configuration and credentials, but it is not an API model-inference call. Any required tunnel credential remains local and is never inserted into the task prompt, repository, or logs.

The current A server exposes only companion.health and companion.eda.doc_api. Tool annotations are hints, not authorization; A's server-side allowlist is authoritative. Do not add write-capable tools until a separate approval design is reviewed.

Official references:
- ChatGPT custom MCP server setup: https://developers.openai.com/api/docs/guides/custom-mcp-server
- Secure MCP Tunnel: https://developers.openai.com/api/docs/guides/secure-mcp-tunnels
- MCP Python SDK v2: https://py.sdk.modelcontextprotocol.io/

## 5. Cloud task manifest

Cloud tasks are declarative data, never executable scripts. Suggested versioned schema:

```json
{
  "schema_version": "1",
  "task_id": "M6-2026-000123",
  "title": "Inspect public demo EDA project",
  "session_backend": "chatgpt_ui",
  "objective": "Read-only inspection of the public demo project",
  "acceptance_criteria": [
    "Record project metadata",
    "Extract components and pins",
    "Compare schematic and PCB net mappings",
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

The task manifest must be authenticated (signed or retrieved from a pinned trusted branch with verified commit ancestry), bounded in size, expiry-checked, and replay-protected. Task IDs are unique. A task cannot choose arbitrary executables, filesystem paths, browser profiles, environment variables, MCP endpoints, tunnel IDs, or tool permissions beyond locally configured policy.

## 6. Lifecycle

```text
CLOUD_TASK_CREATED
  -> B_RECEIVES_TASK
  -> AUTHENTICATE_AND_VALIDATE
  -> RESERVE_TASK_ID_AND_BUDGET
  -> CREATE_TASK_CONTEXT
  -> CREATE_BLANK_CHATGPT_UI_SESSION (zero inference usage)
  -> VERIFY_A_MCP_CONNECTION
  -> SESSION_EXECUTES_THROUGH_A
  -> A_RETURNS_STRUCTURED_EVIDENCE
  -> SESSION_CHECKS_ACCEPTANCE
  -> B_COLLECTS_RESULT
  -> SANITIZE_AND_PUBLISH_OUTBOX
  -> COMPLETED
```

Failure states include `REJECTED`, `WAITING_FOR_USER_AUTH`, `WAITING_FOR_QUOTA`, `A_UNAVAILABLE`, `SESSION_CREATION_FAILED`, `CANCELLED`, and `FAILED`. Never silently fall back from ChatGPT UI to API billing or from a failed real EDA operation to synthetic data.

## 7. Session isolation and project safety

- Each cloud task gets its own task ID, session, context, worktree, and result envelope.
- Do not reuse another task's conversation history by default.
- Inject only the minimum project summary and task-specific files; do not dump the entire ChatGPT history or unrelated user data.
- One Builder per Git worktree. Evaluator remains independent and read-only.
- A's local policy is authoritative even if the session asks for a broader action.
- Read-only tasks may run within the configured allowlist. Any write, project save, DRC, update activation, merge, release, or private-project access requires its separate explicit approval gate.
- No M6 Platform private hardware projects in public tasks or logs.
- B must not expose browser profile data, cookies, credentials, or API keys to the task session.

## 8. Local state and observability

B maintains a local SQLite registry:

- `task_id`, cloud task commit/digest, authenticated requester
- fixed backend (ChatGPT UI only)
- ChatGPT UI session locator and observed conversation title/URL when available
- A worker version and MCP app/tunnel configuration reference (never the tunnel secret)
- worktree/branch, status, start/end times, cancellation state
- output artifact references and sanitized result digest

The cloud outbox contains only sanitized status, task/session IDs, commit SHAs, test results, hashes, and approved evidence. Never upload raw private EDA data, user home paths, browser state, tokens, or secrets.

## 9. Quotas, cost, and stop controls

- Creating a blank ChatGPT UI session is a local UI action and uses no model inference quota.
- Sending the bootstrap prompt and all subsequent model reasoning/tool orchestration consume normal ChatGPT Chat usage.
- D004 does not use OpenAI API tokens, API model billing, or the Work backend.
- If ChatGPT Chat quota is unavailable, B leaves the task queued; it never silently switches to API, Work, or Codex.
- Enforce maximum concurrent sessions, per-task timeouts, tool-call budgets, exponential backoff, and a global stop switch.
- User can cancel a task from the cloud inbox; B signals the session to stop and A rejects further calls for that task ID.

## 10. Implementation phases

1. Freeze D004 architecture, task schema, and threat model.
2. Harden A's MCP service and define per-task read-only tool sets.
3. Establish Secure MCP Tunnel and test one safe tool call manually in ChatGPT.
4. Implement B's inbox validator, SQLite registry, deduplication, and status outbox (no session automation yet).
5. Implement ChatGPT UI automation using Accessibility API, verified shortcuts, and OCR fallback; test blank-chat creation without sending a prompt.
6. Add an explicit pre-submit gate that checks Chat mode, task content, user policy, and ChatGPT quota state; no API fallback.
7. Add cancellation, concurrency limits, quota handling, session recovery, and observability.
8. Independent security evaluation; only then request explicit approval to install/enable B as a per-user LaunchAgent.

## 11. Acceptance criteria

- A cloud task creates exactly one isolated task session; duplicate/replayed tasks do not create extra sessions.
- UI backend creates a new visible ChatGPT conversation through the normal UI, without private endpoints or credential extraction.
- No OpenAI API conversation, API model call, API key, or API token is used by D004 v1.
- Blank-chat creation is verified without submitting a prompt; prompt submission is explicitly classified as ChatGPT quota-consuming.
- The session can call only the tools listed for its task; A independently enforces the same or stricter permissions.
- Session ID/conversation ID maps unambiguously to the cloud task ID.
- Task cancellation stops new tool calls and records a terminal status.
- Quota/authentication/UI failures stop safely and never bypass limits.
- Cloud outbox is sanitized and traceable.
- No task session can modify A's updater, its own trust roots, private EDA projects, or GitHub protected branches.
- No merge or release occurs automatically.


## 12. Implementation status — 2026-12-09

- D004 architecture and threat boundaries are documented in this file.
- Initial task-manifest validator is implemented in `mac_orchestrator/task.py`.
- SQLite task/session registry is implemented in `mac_orchestrator/registry.py`; it claims task IDs atomically, rejects manifest ID reuse, records backend/session references, and enforces lifecycle transitions.
- Tests are in `tests/test_mac_orchestrator.py` and `tests/test_mac_orchestrator_registry.py`.
- Validator accepts only `chatgpt_ui`; API session creation and API model calls are prohibited by the user's zero-API-token requirement.
- It pins the initial repository and branch allowlist, restricts tools to a local allowlist, accepts read-only mode only, bounds runtime/tool-call budgets, checks expiry, rejects duplicate JSON keys, and returns a manifest SHA-256 digest.
- The caller must authenticate the source commit before calling the parser. The parser does not verify signatures or GitHub identity.
- GitHub Actions run `48323457550` completed successfully: 87 tests passed in 0.203 seconds at the task-validator milestone.
- Registry CI run `48324218282` completed successfully: 94 tests passed in 0.309 seconds.
- The user confirmed all Mac-local D004 test commands passed on 2026-12-09; exact console output/count was not retained in the conversation.
- MCP server CI run `48332901924`: base suite passed 101 tests (one optional-SDK test skipped in the dependency-free job); the MCP contract job installed `requirements-mcp.txt` and passed 7 tests.
- The SQLite metadata registry is implemented.
- A read-only MCP server source is implemented in `mac_companion/mcp_server.py`; it exposes only `companion.health` and `companion.eda.doc_api`, binds to loopback, and uses the official MCP Python SDK v2. See `docs/mac-companion-mcp.md`.
- No B polling daemon, ChatGPT UI automation, API conversation creation, Secure MCP Tunnel, or LaunchAgent has been implemented or enabled.
- No API key, browser profile, ChatGPT session, or local EDA project was accessed by this implementation.
- User policy clarification: session creation must use local ChatGPT UI automation and must not incur API token usage. Blank-chat creation is zero-inference; submitting a prompt and model execution still consume normal ChatGPT Chat quota. If the user requires zero quota for inference as well, the task must remain queued rather than being submitted.\n- User policy clarification: session creation must use local ChatGPT UI automation and must not incur API token usage. Blank-chat creation is zero-inference; submitting a prompt and model execution still consume normal ChatGPT Chat quota. If the user requires zero quota for inference as well, the task must remain queued rather than being submitted.
