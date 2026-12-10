# Daemon A — private inbox polling

Status: foreground poller source implemented; not installed, not running, and no LaunchAgent has been created.

## Behavior

Run from the logged-in Mac user account after `gh auth login` has succeeded:

```bash
python3 -m mac_companion.daemon --once
python3 -m mac_companion.daemon --interval 30
```

- `--once` performs one bounded poll and exits.
- Without `--once`, the process polls at the configured interval until Ctrl-C/SIGTERM.
- Default interval is 30 seconds; allowed range 10–3600.
- Maximum tasks per poll is bounded (default 10, maximum 50).
- Local state reuses `~/Library/Application Support/M6 EDA Agent/cloud-probe` so the foreground daemon shares the one-shot probe ledger and does not replay A-DOCTOR-001/A-DOCTOR-002.

## Trust boundary

- Uses the existing GitHub CLI authentication; no OpenAI API key or API token.
- Pins repository `jason-xhy/m6-eda-agent-control`, actor `jason-xhy`, and branch `main`.
- Requires the control repository to be private.
- Only flat `inbox/a/<task-id>.json` files are considered.
- The latest commit touching each task file must be authored and committed by the trusted GitHub actor.
- Manifest SHA-256, task ID, commit parent, schema, expiry and operation allowlist are rechecked before execution.
- Operations remain fixed read-only CLI calls. No shell, arbitrary code, project path or session ID can be supplied by the task.
- Results are sanitized and uploaded to `outbox/a/`.

## Important limitations

- This is a foreground daemon prototype, not a LaunchAgent. It can run with `python3 -m mac_companion.daemon --interval 30`; `--once` performs a single poll.
- It does not auto-update itself. D003 signature verification, staging, activation and rollback remain separate work.
- The SQLite ledger tracks claimed, executed and published states and migrates the previous four-column schema. Published/completed tasks are skipped locally before repeated GitHub content queries; tasks stuck in `claimed` are surfaced as `TaskRecoveryRequired` and are not replayed. If execution and local result persistence succeed but GitHub publication fails, the next poll reuses the saved result and retries publication without rerunning the CLI. A byte-identical existing outbox result is treated as already published; conflicting content is never overwritten. A crash while status is still `claimed` remains fail-closed and requires local diagnosis; do not delete the ledger or replay the task.
- The GitHub CLI subprocess receives only PATH/HOME/LANG/LC_ALL and GitHub CLI prompt flags; OpenAI API keys and unrelated environment variables are not inherited.
- It does not create ChatGPT sessions (Daemon B's responsibility).
- It does not invoke EDA JavaScript or access any project. The current operations are CLI version/doctor/help/API-doc queries only.
- Do not run as root. Do not install a LaunchAgent until independent security review and explicit user approval.


## CI evidence — 2026-12-09/10

At commit `c5c9b9213c5c0b564fb27eb47914467968bb6b0c`:
- Main test job: 166 tests collected, 154 passed, 12 optional dependency tests skipped.
- MCP contract job: 14 tests passed.
- Updater contract job: 17 tests passed with `cryptography` installed.
- All three GitHub Actions jobs succeeded.

This does not constitute Mac installation or end-to-end daemon acceptance. The user must still explicitly start the foreground poller; no LaunchAgent is installed.


## First automated CLI discovery tasks queued

The private control repository contains two trusted, read-only tasks awaiting Daemon A:

| Task ID | Operation | Task commit |
|---|---|---|
| `A-INVOKE-HELP-001` | `eda.invoke_help` | `7cf704584b6862e1f4e775cb775cedc19ddd0fa0` |
| `A-FUNCTIONS-HELP-001` | `eda.functions_help` | `4080871ea2ede5c476c2a340d0da83fb0dabcb99` |

Both commits were checked to have author and committer `jason-xhy`, and each manifest's `requested_by_commit` matches its commit's parent. Expiry: 2026-12-12 00:00 UTC. The tasks execute only fixed CLI help commands; no editor session is enumerated and no project is accessed.

Once the foreground daemon is started, it will discover and publish these tasks automatically. Previously completed A-DOCTOR tasks share the same local ledger and will not be replayed.


## Reliable transport improvements — F002

- `mac_companion/delivery.py` adds a reusable local SQLite delivery queue with idempotent enqueue, atomic claims, verified receipts, bounded exponential retry for definite non-delivery, and an `unknown` quarantine for ambiguous sends.
- The queue enforces a private state directory (0700) and database file (0600).
- `mac_companion/cloud_probe.github()` now retries transient/time-out GET requests up to three attempts with bounded backoff. It does not automatically retry PUT.
- GitHub result PUT still uses read-after-write reconciliation: only byte-identical existing content is accepted after an ambiguous response; conflicts are never overwritten.
- The queue is not yet wired into Daemon B's ChatGPT UI message submission. The UI sender must never automatically resubmit after an ambiguous click/timeout; it must reconcile the visible conversation first.
- CI run `48428373310` passed at commit `2d8d0a3ced876a919b11010dd1fc421276245120`: base suite 187 collected (175 passed, 12 skipped), MCP contract passed, updater contract passed.
- No LaunchAgent is installed and no daemon is running persistently.


## Outbox recovery independent of task expiry

An already executed, locally recorded task result is now recovered from the SQLite ledger and its exact task-specific result file, with SHA-256, size, task ID, original commit and allowlisted operation checks. The publisher uses the same verified bytes, rather than reading an unchecked second copy. The private repository and actor are verified again at publication. An expired or removed inbox manifest no longer blocks delivery of previously saved evidence; it does not permit any new EDA execution. Inbox deletion is not a cancellation protocol for completed work. The poller processes a bounded batch of saved results before new work and never re-executes an executed or claimed task. Corrupt results and mismatched pins remain blocked. The regression tests simulate lost acknowledgement, unavailable original manifest, and damaged local result. No Mac deployment or independent evaluation is implied.


## Unified foreground Mac trial

The explicitly started local_runtime entry point runs A, watchdog and the
private status mirror using the existing Mac Application Support directory
and existing cloud-probe ledger. It does not run B or submit model requests.
The preflight checks macOS, non-root non-SSH execution, local state directory
permissions, the installed EDA CLI, GitHub private control repository and
identity, and a healthy EDA doctor result. It does not install or change
permissions. From an independently reviewed, pinned candidate checkout:

    python3 -u -m mac_companion.local_runtime --confirm-readonly --prepare-local

A single explicit invocation checks the current console user and SSH/root
status, detects matching existing same-user Python worker processes (reports
only PID and module), validates dedicated directory and existing state file
ownership/types, verifies the installed EDA CLI and pinned GitHub control
identity, and checks the EDA bridge. With --prepare-local it can restrict
only owned dedicated state directories to 0700 and use LaunchServices to
open the fixed EDA application if the initial doctor is unhealthy, followed
by bounded doctor checks. It does not close, restart or open a project in EDA.
The application itself may restore previous windows. Without this option,
checks do not launch EDA or change directory permissions. --check remains
diagnostic-only and cannot be combined with --prepare-local.

If a conflicting worker is found, report all available check results and
the PID/module, then stop before starting workers. Do not send signals to
legacy workers, delete or reset the ledger. The process scan is advisory
and recognizes known -m Python module invocations; it is not a security
boundary or a guarantee against races with other processes. An exclusive
lock prevents two instances of this launcher. The worker threads have independent
loops, so GitHub status sync does not block the local watchdog timer. If a
worker exits unexpectedly the launcher requests cooperative stop of its own
workers; it does not kill EDA, auto-restart, or replay tasks. Ctrl-C requests
the same stop; a currently running bounded poll may finish before exit.
Do not run git pull or replace its code while it is active.

If a directory is a symlink, belongs to another user, or a known state file
is not a regular single-link owned file, stop for local review. Preparation
may only modify the permissions of the two dedicated directories; never
change unrelated Application Support permissions.
The cloud status mirror only contains the already-defined sanitized counts
and enums; help/doc output follows the existing bounded redaction policy.
CI tests of this launcher are offline, not a Mac soak test. No launchd service
is installed; separate reviewed process supervision, B, task authorization
and signed update activation remain pending.


## SSH-triggered temporary GUI trial

From the same non-root account via SSH, run:

    python3 -u -m mac_companion.ssh_runtime --confirm-readonly

This requires the account to already own the logged-in Mac console. It checks
the GUI launchd domain, checks for an existing job and known worker processes,
and prepares a temporary job plist and private logs under the dedicated
Application Support state directory (not Library/LaunchAgents). The job
runs the fixed local_runtime command in the Aqua domain, with an explicit
Aqua manager check, and performs the same consolidated preflight/EDA doctor.
No sudo, TCC expansion, system LaunchDaemon, login auto-start, or KeepAlive
is requested. It may continue after SSH disconnect while the GUI session
exists; logout or reboot can stop it. No promise of persistent recovery.

The SSH entry point checks a startup observation for a bounded period.
launch_requested means the bootstrap request was accepted or reconciled,
not that workers ran; preflight_passed means child checks passed;
worker_observed means a new watchdog observation saw A recently;
blocked gives a stable reason. Log paths refer to local private files.
Run `python3 -m mac_companion.ssh_runtime --status` to check registration
only. If the OS denies bootstrap from SSH or the GUI user is logged out,
report the reason rather than using sudo or bypassing local permissions.
An already registered service is not restarted automatically; inspect it
before an explicit stop or replacement. The fixed label is
io.m6eda.factory.readonly-pilot. Tests exercise the handoff contract using
mocked launchctl and a separate CLI process, not the user's actual GUI.


## Bridge-blocked SSH trial recovery

The first real SSH handoff on 2026-12-10 reached the Aqua worker and passed
the environment, state, GitHub identity and CLI checks, but EDA Bridge
health was not verified. The runtime now records bounded doctor flags,
exit status, elapsed time, retry count and whether TMPDIR was present;
it does not return raw doctor output. This is diagnostic, not a root-cause
determination.

With explicit consent, a subsequent invocation can replace ONLY a previously
registered, inactive, exit-code-2 pilot with its own private plist and a
preflight Bridge-blocked log. It rechecks job identity and absence of
known workers before bootout; it never terminates EDA or an active pilot.
The launchctl text parser is conservative and may refuse unfamiliar output.
Run:

    python3 -u -m mac_companion.ssh_runtime --confirm-readonly --recover-blocked --allow-bridge-degraded

The last flag permits the current fixed allowlist (doctor, invoke --help,
functions --help and doc api), watchdog and mirror to run despite the
Bridge diagnostic. It is not permission to access EDA projects, invoke
JavaScript or assume that help/doc commands succeeded. Actual CLI results
are recorded; no simulated results or artificial healthy Bridge status.
Other prerequisite failures continue to block startup. Future Bridge-
dependent operations need their own per-operation health gate before
being added to this pilot.


## First read-only Mac trial: startup observation regression

On 2026-12-10 the second real SSH invocation at 07affc94 returned
GUI_WORKER_BLOCKED with empty checks. Independently, the private control
repository received new successful CLI doc-api results and a real watchdog
status mirror observing A in polling/recent. These establish real partial
A/Watchdog/status-sync operation, not a healthy Bridge or live B session.
Do not restart a functioning pilot merely because the SSH observer reported
a startup failure.

The previous observer classified every status=blocked line as terminal,
including recoverable watchdog scan errors carrying error_type and no
reason. The actual local startup log has not been inspected in this chat,
so the exact original scan error is unknown. The revised observer preserves
preflight checks, continues observing after such transient scan failures,
reports the count and last sanitized error type, and recognizes later
worker observations or an explicit terminal launcher reason. A later stale
snapshot or scan failure does not inherit an earlier successful status.
The launcher now emits OWNED_WORKER_EXITED for a nonzero worker-group exit.

The read-only SSH CLI --inspect-log accepts only a private prior pilot
stdout.jsonl path within the dedicated ssh-pilot/run-* directory, without
launchctl calls or any process changes. It reports historical observation,
not current liveness. Black-box external-process and white-box regression
tests exercise the original false-negative pattern, recovery and genuine
terminal failures. This patch is not activated in the already running
07affc94 pilot; preserve that worktree and do not restart it to test logging.
