# A-001 — Mac Companion MCP service

Status: read-only MCP server source implemented; not yet installed on the Mac. It has not been installed or started on the user's Mac, and no Secure MCP Tunnel has been created.

## Purpose

Expose the existing Mac Companion's narrow, read-only EDA metadata operations as MCP tools so a ChatGPT task session or daemon B can call them through a supported MCP host.

## Implemented files

- `mac_companion/tools.py`: fixed read-only CLI operations and redacted structured results.
- `mac_companion/mcp_server.py`: official MCP Python SDK v2 server.
- `requirements-mcp.txt`: optional `mcp>=2,<3` dependency.
- `tests/test_mac_companion_tools.py`: tests for operation allowlisting, health aggregation, timeout bounds, shell disabled, and minimal environment.
- `tests/test_mcp_server.py`: SDK-optional server import and loopback binding test.

## Exposed tools

| MCP tool | Behavior |
|---|---|
| `companion.health` | Runs fixed CLI version and Bridge doctor checks; does not target an EDA project |
| `companion.eda.doc_api` | Queries the installed EDA API reference using validated class/method identifiers; does not invoke the documented API |
| `companion.eda.invoke_help` | Reads `LCEDA-Pro invoke --help`; does not invoke JavaScript |
| `companion.eda.functions_help` | Reads `LCEDA-Pro functions --help`; does not inspect a session |

No MCP tools currently expose:

- arbitrary shell/Python/AppleScript execution;
- EDA `invoke`;
- project/session opening or selection;
- project data read/write/export/save;
- DRC;
- Git commit/push/merge/release;
- Companion update activation.

Tool annotations declare read-only behavior, but annotations are hints only. The server's own allowlist and fixed subprocess argument mapping enforce the actual boundary.

### D004 execution composition

Offline composition injects the A-owned admission port into the guarded MCP
adapter. The port exposes reservation and completion. A checks the active
attempt, lease, manifest and runtime deadlines, allowlist and read-only
parameters before reserving in SQLite. Guarded fixtures expose health and
documentation and require the matching scope. The ordinary listener retains
its four tools and rejects D004-scoped requests.

The old D004 flags are rejected at startup, including a complete
`--d004 --supervisor-db ... --task-id ... --attempt ...` binding. A deployment
needs a trusted A endpoint and OS restrictions that deny the listener direct
access to A state. The offline composition uses a local object in one process.

Cancellation, reservation and sealing serialize through A. Trusted local
control can cancel the active attempt via
`supervisor.cancel_task(..., expected_running_attempt=n)`. A trusted completion
source must request the seal. A call reserved before cancellation or sealing
can finish within its read-only boundary. A failed outcome write consumes the
reservation and leaves the sealed snapshot pending.

`compare_sealed_native_turn` is an offline diagnostic over the complete native
reader and A's terminal snapshot. It compares the receipt and canonical full
result object digest for each call. The digest excludes the added receipt.
The formal collector and outbox still require their existing trusted proof
and separately bind the published bytes. Older receipt-only reads provide
historical correlation. Tasks created without persisted manifest expiry
require a newly authorized task before guarded execution.

Scope correlates evidence. It cannot identify a caller or establish which
Chat conversation can reach this listener. Formal use still requires a
verified isolation boundary, delivery and result provenance, and independent
acceptance. The ordinary Chat send adapter remains held in this candidate.

## Network boundary

The server binds to `127.0.0.1:8765` only and exposes Streamable HTTP at:

`http://127.0.0.1:8765/mcp`

It uses stateless HTTP and JSON responses. Do not change the host to `0.0.0.0` and do not publish port 8765 to the internet.

For ChatGPT access, use OpenAI Secure MCP Tunnel. The tunnel client makes outbound HTTPS connections and forwards requests to the local MCP endpoint; it avoids opening inbound firewall ports. Tunnel creation/use requires the appropriate Platform organization permissions, a tunnel ID, and a runtime API key. Keep the key in local secure configuration and out of Git, task manifests, screenshots, and logs.

Official docs:
- MCP Python SDK v2: https://py.sdk.modelcontextprotocol.io/
- Running Streamable HTTP servers: https://py.sdk.modelcontextprotocol.io/run/
- MCP tools and read-only annotations: https://py.sdk.modelcontextprotocol.io/servers/tools/
- ChatGPT custom MCP server setup: https://developers.openai.com/api/docs/guides/custom-mcp-server
- Secure MCP Tunnel: https://developers.openai.com/api/docs/guides/secure-mcp-tunnels
- Tunnel client: https://github.com/openai/tunnel-client

## Local setup (not yet executed)

Use a dedicated virtual environment; do not install dependencies globally:

```bash
python3 -m venv .venv-mcp
source .venv-mcp/bin/activate
python -m pip install -r requirements-mcp.txt
python -m mac_companion.mcp_server
```

Expected local endpoint: `http://127.0.0.1:8765/mcp`.

For a local protocol smoke test, use MCP Inspector in another terminal:

```bash
npx -y @modelcontextprotocol/inspector
```

Connect the Inspector to the local endpoint and verify that only the four read-only tools above are listed. Call `companion.health` and `companion.eda.doc_api` for a known class. Do not call any tool against a private project; these two tools do not accept a project/session identifier.

Stop the server with Ctrl-C. No LaunchAgent is installed by this procedure.

## Test and CI

The default offline test job does not require the optional MCP SDK. The `mcp-contract` CI job installs `requirements-mcp.txt` and runs the MCP server/tool contract tests.

A successful CI run is not proof of local Mac runtime compatibility. Record the Mac Python version, MCP SDK version, exact commands, tool listing, sample responses, and exit codes after local execution.

## Secure MCP Tunnel rollout gate

Before ChatGPT can call this local service:

1. Run the server locally and verify the loopback endpoint.
2. Inspect the currently installed/available `tunnel-client` version and its actual `help quickstart` output.
3. Verify the user's intended Platform organization and ChatGPT workspace.
4. Confirm Tunnels Read/Manage for tunnel administration and Tunnels Read/Use for the runtime and connector operator.
5. Create or reuse a tunnel; do not paste API keys into ChatGPT or commit them.
6. Configure `tunnel-client` to forward to `http://127.0.0.1:8765/mcp`.
7. Run `tunnel-client doctor --profile <name> --explain` and verify readiness.
8. Add a private custom MCP app in ChatGPT using Connection: Tunnel, then make one safe `companion.health` call.
9. Only after a successful ChatGPT tool call should the connection be marked complete.

If Platform permissions, API key availability, or usage quota blocks the tunnel, stop and report the exact blocker. Do not switch silently to a public endpoint or a different billing backend.

## Acceptance criteria

- Only four read-only tools are exposed.
- Server listens on loopback, not a public interface.
- No operation accepts a caller-selected executable, working directory, project path, environment, arbitrary CLI flags, or script.
- Subprocess uses argument vectors and `shell=False`, bounded timeout, and a minimal environment.
- Output is bounded and redacted before returning to the model.
- Existing user EDA sessions and private project files are not accessed.
- MCP Inspector and ChatGPT Tunnel smoke tests are separately recorded.
- A separate Evaluator reviews the server and tool policy before enabling persistent services.
