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

## 3. Two session backends — do not confuse them

### Backend 1: ChatGPT UI conversation (matches the requested visible ChatGPT experience)

B uses visible UI automation against the user's already-authenticated ChatGPT web or desktop session:

1. Open a new ChatGPT conversation using the normal UI.
2. Enter a task-specific bootstrap prompt containing the task ID, objective, acceptance criteria, and constraints.
3. The task session uses the previously installed M6 Companion custom MCP app to communicate with A.
4. B monitors the UI session and records the task/session mapping and result.

Important constraints:

- Current public OpenAI documentation describes creating API Conversations, but does not document a public endpoint for creating a consumer ChatGPT web/desktop conversation. Therefore this backend is UI automation, not a supported ChatGPT conversation-creation API.
- Use normal visible UI interactions only. Do not call undocumented private ChatGPT endpoints, read browser cookies, extract tokens, or reuse internal web-app APIs.
- UI automation is inherently more fragile: layout changes, login expiry, MFA, browser focus, dialogs, and ChatGPT usage limits can interrupt it.
- B must stop and report if the account is logged out, the app is unavailable, or the expected new-chat UI cannot be verified. It must not try to bypass authentication or usage limits.
- This mode uses the user's ChatGPT account and its applicable plan/usage limits.

### Backend 2: OpenAI API conversation (headless automation alternative)

OpenAI documents a Conversations API:

- `POST /v1/conversations` creates an API conversation object and returns a `conv_...` ID.
- Subsequent `POST /v1/responses` calls can attach to that conversation using the `conversation` parameter; input and output items are stored in that API conversation.
- The Responses API supports MCP tools. A local/private MCP server can be reached with a Secure MCP Tunnel using `tunnel_id`, without exposing A's MCP server to the public internet.

This is an **OpenAI API conversation**, not a new conversation displayed in the user's ChatGPT sidebar. It is the more reliable backend for fully unattended orchestration, but requires an API organization/key and is billed under API usage rules, separate from the ChatGPT subscription. Any eligible linked API credit benefit must be checked and explicitly activated; do not assume ChatGPT subscription usage automatically covers API calls.

Official references:
- Conversations API create: https://developers.openai.com/api/reference/resources/conversations/methods/create
- Responses API create and `conversation` parameter: https://developers.openai.com/api/reference/resources/responses/methods/create
- MCP servers and Secure MCP Tunnel: https://developers.openai.com/api/docs/guides/tools-connectors-mcp
- Secure MCP Tunnel: https://developers.openai.com/api/docs/guides/secure-mcp-tunnels
- ChatGPT custom MCP server setup, including Tunnel: https://developers.openai.com/api/docs/guides/custom-mcp-server
- Separate ChatGPT and API billing: https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform

## 4. Connecting a ChatGPT UI session to A

For the UI backend, provision the A MCP server once using the official ChatGPT custom MCP app flow:

1. A runs a local MCP HTTP service bound only to loopback/private interface.
2. OpenAI Secure MCP Tunnel provides outbound-only connectivity; do not expose A's local port directly to the public internet.
3. In ChatGPT web, add a custom MCP server and select Tunnel; configure authentication and install the resulting app.
4. Each new task conversation invokes only the installed M6 Companion app/tools that are permitted for that task.

ChatGPT custom MCP apps can expose read and write tools. Therefore A must publish a minimal per-task tool set and enforce permissions server-side. The model's tool selection is not an authorization boundary.

For API backend, B supplies the tunnel ID in the Responses API MCP tool definition. Require approval by default; allow only explicit task-specific tool names. Never use `require_approval: never` for write-capable tools.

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
    "companion.eda.doc_api",
    "companion.eda.read_demo_project"
  ],
  "mode": "read_only",
  "max_runtime_minutes": 30,
  "max_tool_calls": 100,
  "expires_at": "2026-12-10T00:00:00Z"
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
  -> CREATE_CHATGPT_UI_SESSION or API_CONVERSATION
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
- backend (`chatgpt_ui` or `openai_api`)
- ChatGPT UI session metadata or API `conversation_id`
- A worker version and MCP app/tunnel configuration reference (never the tunnel secret)
- worktree/branch, status, start/end times, cancellation state
- output artifact references and sanitized result digest

The cloud outbox contains only sanitized status, task/session IDs, commit SHAs, test results, hashes, and approved evidence. Never upload raw private EDA data, user home paths, browser state, tokens, or secrets.

## 9. Quotas, cost, and stop controls

- ChatGPT UI backend is subject to ChatGPT plan limits and UI availability.
- API backend uses separate API billing and rate limits. B must have explicit per-task and monthly spend caps.
- No automatic switch to another backend if a quota or billing limit is reached.
- Enforce maximum concurrent sessions, per-task timeouts, tool-call budgets, exponential backoff, and a global stop switch.
- User can cancel a task from the cloud inbox; B signals the session to stop and A rejects further calls for that task ID.

## 10. Implementation phases

1. Freeze D004 architecture, task schema, and threat model.
2. Harden A's MCP service and define per-task read-only tool sets.
3. Establish Secure MCP Tunnel and test one safe tool call manually in ChatGPT.
4. Implement B's inbox validator, SQLite registry, deduplication, and status outbox (no session automation yet).
5. Implement API backend proof of concept using Conversations + Responses + `tunnel_id` (headless, separately billed).
6. Implement ChatGPT UI backend with visible UI automation and the installed M6 Companion app; verify new-chat creation and tool call end to end.
7. Add cancellation, concurrency limits, quota handling, session recovery, and observability.
8. Independent security evaluation; only then request explicit approval to install/enable B as a LaunchAgent.

## 11. Acceptance criteria

- A cloud task creates exactly one isolated task session; duplicate/replayed tasks do not create extra sessions.
- UI backend creates a new visible ChatGPT conversation through the normal UI, without private endpoints or credential extraction.
- API backend creates a distinct API conversation and uses the configured Secure MCP Tunnel to reach A.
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
- Validator supports the explicit `chatgpt_ui` and `openai_api` backend labels, but does not create either kind of session.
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
