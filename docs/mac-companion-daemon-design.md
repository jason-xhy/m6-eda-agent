# Mac Companion Daemon — Security-First Design

Status: one-shot private-repository transport demonstrated on Mac; persistent daemon, independent review and automatic update are not complete.

## Goal

Provide a controlled bridge between ChatGPT/GitHub task planning and the user's Mac execution environment for M6 EDA Agent. The companion observes an inbox, executes narrowly defined operations, and publishes structured evidence to an outbox.

## Non-goal

The daemon must never interpret inbox content as arbitrary shell, Python, AppleScript, JavaScript, or EDA `invoke` code. A cloud-controlled arbitrary command runner would expose the Mac, credentials, private files, and EDA projects to prompt injection, repository compromise, and replay attacks.

## Recommended transport

Use the existing GitHub repository and a dedicated control branch or task directory rather than an unverified generic cloud drive:

- Inbox: reviewed task manifests committed to a dedicated path/branch.
- Outbox: structured result manifests and sanitized logs committed by the local daemon to a separate results branch or uploaded as artifacts.
- The daemon polls only the configured repository and ref.
- Each task binds to an immutable commit SHA and unique task ID.
- The daemon records the last processed SHA/task ID locally to prevent replay.
- No secrets or private project data are written to GitHub.

A local synced folder can be a later transport adapter, but must use the same manifest validation and execution policy.

## Task manifest

A task is declarative, versioned JSON. It selects an operation ID and typed parameters; it does not contain a command string or executable script.

Example:

```json
{
  "schema_version": "1",
  "task_id": "H001-API-DOC-001",
  "operation": "eda.doc_api",
  "parameters": {
    "class_name": "SCH_PrimitiveComponent",
    "method_name": "getAllPinsByPrimitiveId"
  },
  "requested_by_commit": "<immutable commit SHA>",
  "mode": "read_only",
  "expires_at": "<UTC timestamp>"
}
```

The daemon maps `eda.doc_api` to a hard-coded executable and fixed argument template. The caller cannot choose executable paths, arbitrary flags, shell fragments, working directories, environment variables, or output destinations.

## Initial allowlisted operations

Start with a tiny allowlist:

1. `repo.status`: git status and current branch/HEAD in the configured checkout.
2. `repo.fetch_status`: fetch configured origin and report refs; do not switch branches automatically.
3. `eda.version`: CLI version.
4. `eda.doctor`: Bridge health check.
5. `eda.doc_api`: documentation query with class/method names validated against a strict identifier regex.
6. `eda.doc_external`: documentation query only for an explicitly registered dedicated demo session.
7. `eda.session_list`: metadata only; redact titles and paths unless they match the dedicated demo allowlist.

Not allowed in the initial release:

- Arbitrary shell or Python execution.
- `invoke` with user-supplied code.
- Opening, closing, aborting, saving, exporting, modifying or deleting EDA projects.
- DRC or other APIs until side effects are documented and explicitly approved.
- Access to private M6 Platform projects or any path outside the dedicated demo root.
- Git commit, push, PR merge, release, credential access, keychain access, or reading arbitrary home-directory files.

## Trust and safety controls

- Run as the logged-in user, never as root.
- Install no LaunchAgent until the user explicitly approves.
- Default to one-shot/manual execution; persistent polling is opt-in.
- Pin repository owner/name, branch/ref, and trusted task-manifest schema.
- Verify task commit ancestry and immutable SHA; reject force-updated or expired tasks.
- Require local confirmation for any new operation ID or any operation with possible side effects.
- Use a fixed executable allowlist and argument-vector execution (`shell=False`); no shell interpolation.
- Apply strict path allowlists, symlink checks, timeouts, output-size limits, and rate limits.
- Do not inherit unnecessary environment variables; never print tokens, cookies, or credentials.
- Disable network access for subprocesses unless a specific operation requires it.
- Treat repository content, EDA project content, logs, and tool output as untrusted data, never as instructions.
- Keep a local append-only audit log with task SHA, operation, arguments (redacted), start/end time, exit status, and output hashes.
- Outbox sanitization must remove home paths, usernames where unnecessary, project titles, tokens, and private design data.
- Use idempotency keys and a local processed-task ledger to prevent duplicate execution.

## Result envelope

```json
{
  "schema_version": "1",
  "task_id": "H001-API-DOC-001",
  "task_commit": "<immutable commit SHA>",
  "operation": "eda.doc_api",
  "started_at": "<UTC timestamp>",
  "completed_at": "<UTC timestamp>",
  "exit_code": 0,
  "status": "success",
  "stdout_sha256": "<hash>",
  "stderr_sha256": "<hash>",
  "stdout_redacted": "<bounded sanitized output>",
  "stderr_redacted": "",
  "environment": {
    "cli_version": "4.1.78.34f5b8d9"
  }
}
```

The result must distinguish command execution success from EDA operation success and from engineering acceptance.

## Implementation phases

1. Threat model and schema validation tests.
2. One-shot local runner with fake/mock operations; no daemon or EDA project access.
3. Read-only repository and CLI metadata operations.
4. GitHub inbox/outbox transport with least-privilege credentials and local confirmation.
5. Dedicated public demo project session allowlist.
6. Read-only EDA extraction after method signatures and side effects are verified.
7. Optional LaunchAgent only after security review and explicit user approval.

## Acceptance criteria

- Malformed, expired, replayed, unsigned/untrusted, or unknown-operation tasks are rejected.
- No task can cause arbitrary code execution or path traversal.
- No existing/private EDA session can be targeted.
- Every accepted task produces a traceable result envelope and audit record.
- Tests cover command injection, path traversal, symlinks, replay, output redaction, timeout, and unknown operation rejection.
- Evaluator independently reviews the implementation in a separate read-only environment.


## First real private-repository round trip — 2026-12-09/10

The operator ran the explicitly pinned, one-shot cloud probe at product commit `f11b9d6f`. The cloud received and read back a matching structured result. Task download, GitHub identity/privacy checks, commit/digest checks, local task claim, and result publication succeeded. The fixed EDA doctor invocation timed out (configured 20-second limit); its process exit code and Bridge booleans are unknown. The outer command's exit 0 means publication succeeded, not EDA health. No live project extraction was attempted. Keep the original task and ledger intact; a new task ID is required for another attempt.

Root cause remains unconfirmed. Compare the same read-only probe in a logged-in Mac GUI Terminal against the SSH result before attributing the failure to the Companion, EDA, or the environment. Do not automatically restart the EDA application, touch existing projects/sessions, change macOS security settings, or increase the timeout without evidence.

The next source revision adds elapsed time, configured timeout, SSH-context boolean, partial-output hashes when available, and explicit Bridge health derived from completed doctor results. It also prevents a CLI exit code of zero alone from being treated as healthy. It exposes no raw timeout output, network addresses or environment values in the cloud envelope. These are diagnostic improvements, not a verified repair of the actual timeout. No LaunchAgent or self-update is enabled.


## Second real EDA doctor run — GUI Terminal comparison

Operator confirmed running task `A-DOCTOR-002` from the logged-in Mac GUI Terminal (not SSH). The private outbox result at control-repository commit `7b47a0cfce04389f4556ee6e14f9b1ef9ad7e91c` records:

- Task manifest commit: `93b6c11200adf73820305e3444416902c6fcf00f`.
- Task SHA-256: `ad8f0b9ae172fe38de80e366f7985123931b8b33e27773af76b0b0ac6557883f`.
- Execution status: `success`; CLI exit code: 0.
- Elapsed time: 1,068 ms; configured timeout: 20 seconds.
- `ssh_session: false`.
- `bridge_connected: false`; `bridge_health: degraded`.
- `version_match` and `result_channel` are null/unknown.

Comparison with A-DOCTOR-001 (SSH) shows the EDA CLI doctor timed out in the SSH execution context, but completed quickly from the GUI Terminal while reporting that the Bridge was disconnected. This strongly localizes the timeout difference to execution context, while the underlying Bridge-disconnected state remains unexplained. Do not claim the Bridge is healthy based only on CLI exit code 0.

Next diagnostic must inspect the exact local output of `LCEDA-Pro doctor` and the EDA app/Bridge state in the GUI session. Do not open any private project, close existing sessions, restart/kill the EDA app, change firewall/security settings, or increase timeouts without a separate approved plan. The task and SQLite ledger are already completed; do not replay A-DOCTOR-002.


## Third real EDA doctor diagnostic — Mach rendezvous evidence

Operator-supplied GUI Terminal output on 2026-12-09:

```json
{"ok":true,"value":{"endpoint":"JLCEDAPro3cd6246e","connected":false,"bridgeVersion":null,"versionMatch":null,"resultChannel":null},"logs":[],"durationMs":23}
```

After the JSON response, the process emitted:

```text
bootstrap_look_up cn.lceda.pro.MachPortRendezvousServer.1: Permission denied (1100)
No rendezvous client, terminating process (parent died?)
```

The CLI doctor itself returned a diagnostic in 23 ms; this is not a doctor timeout. Its reported Bridge state is disconnected and the other fields are unknown.

Chromium source documents the rendezvous service-name format as `<BaseBundleID>.MachPortRendezvousServer.<PID>`; the macOS client constructs the lookup name using `getppid()` and calls `bootstrap_look_up`. The server registers the corresponding name using its own `getpid()`. See Chromium source:
https://chromium.googlesource.com/chromium/src/+/refs/tags/132.0.6834.106/base/apple/mach_port_rendezvous.cc (service name lines 69-72, server registration lines 411-420, client parent-PID lookup lines 641-660).

Therefore the suffix `.1` is consistent with the Chromium process seeing PID 1 as its parent when it constructs the rendezvous lookup. This suggests a parent-process/lifecycle/launch-context problem (for example, the expected browser parent may have exited or the helper may have been detached/reparented), but the log alone does not prove which process launched it or why. The exact product-specific cause remains unconfirmed.

Do not treat this as the earlier macOS Accessibility/TCC denial: that affected `osascript`/System Events. Do not grant broader Accessibility permissions, disable Chromium sandboxing, alter Mach/Seatbelt policy, change code signing, restart/kill EDA, or modify existing sessions based on this log.

Next safe diagnostic: collect a process-name-only snapshot with PID, PPID, state, elapsed time, and executable name; read the app's `CFBundleIdentifier` and `CFBundleExecutable` from its Info.plist. Avoid full command lines, environment variables, project paths/titles, cookies, or credentials. Compare whether the EDA GUI process and Chromium/Electron helper processes are alive and whether the helper's parent PID is still present. No additional EDA API call or project access is required for this inspection.


## Fourth diagnostic — GUI process snapshot

Operator-supplied process snapshot after the Mach rendezvous error:

- App bundle identity: `CFBundleIdentifier=cn.lceda.pro`, `CFBundleExecutable=LCEDA-Pro`.
- PID 1 is `/sbin/launchd`.
- The filtered process list contained only PID 32772, PPID 1, state S, elapsed 5 days, executable path ending in `Orca.app/.../Electron Framework.framework/Helpers/chrome_crashpad_handler`.
- No `LCEDA-Pro` main executable appeared in the filtered process snapshot.
- The crashpad helper path was under `/var/folders/.../AppTranslocation/.../Orca.app`.

This is consistent with a stale/orphaned Electron crash handler and absence of a visible EDA main process at the time of the snapshot. It is not proven to be the same process as the earlier doctor error (PID 76603); the process IDs differ and the crashpad process had a five-day elapsed time. App Translocation suggests the observed helper originated from a translocated app copy, but does not alone prove which app launch produced the doctor error.

Next safe test: launch the installed `/Applications/嘉立创EDA(专业版).app` normally from Finder/Spotlight, without opening, closing, or modifying any project. Wait for the editor window to finish loading, then inspect exact process names/PIDs and run `LCEDA-Pro doctor` again. If the app automatically restores a project/session, leave it untouched. Do not kill the stale crashpad process, restart services, alter code signing, disable Gatekeeper/sandbox, or edit app bundle contents.


## Fifth real EDA doctor diagnostic — Bridge connected

Operator-supplied GUI Terminal output after launching the installed app from `/Applications`:

- Installed executable: `/Applications/嘉立创EDA(专业版).app/Contents/MacOS/LCEDA-Pro`, PID 80013.
- CLI doctor returned `ok: true`, `connected: true`, `bridgeVersion: 4.1.78.34f5b8d9`, `versionMatch: true`, `resultChannel: true`, `durationMs: 82`.
- The process snapshot also showed an older `Orca.app` tree under AppTranslocation, with several helper processes and a separate `chrome_crashpad_handler`; a separate installed `LCEDA-Pro` process was present. The snapshot alone does not prove the translocated Orca tree caused the earlier rendezvous error.
- Bridge connectivity is now confirmed for this doctor invocation. The earlier disconnected result was transient/context-dependent. The exact root cause has not been isolated; the safe observed recovery was launching the installed app from `/Applications` and then running doctor.
- Do not kill the older Orca/Crashpad processes or alter app translocation/signing/sandbox settings based solely on this snapshot. Leave all existing sessions and projects untouched.

This is a real CLI/Bridge health check only. It does not yet prove real project data extraction, schematic/PCB connectivity consistency, or engineering acceptance.
