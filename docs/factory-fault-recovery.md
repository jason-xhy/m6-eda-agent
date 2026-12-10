# F007 — Fault observation and bounded recovery

Status: first policy/CLI candidate only. No live repair loop, durable fault event
store, or automatic deployment is enabled. F003 remains the task-state owner and
F002 remains the delivery-state owner. F006 will project incident observations;
it must not authorize a recovery action.

## Incident and requirement

On 2026-12-10 a JavaScript orchestration-tool invocation failed during parsing
with "SyntaxError: missing ) after argument list". No action from that invocation
was established as executed. The failure was observed in the interactive
conversation, but the next repair attempt was not reliably initiated. A later
independent task produced a verified GitHub commit. The local Mac watchdog does
not observe the execution environment of the interactive orchestration tool.
This incident is not proof that the Mac runner stopped.

Existing F002 delivery quarantine, F003 lease recovery and Watchdog timeouts
are valuable but do not cover the whole tool-failure/repair lifecycle.

## Architecture

1. A trusted executor observes each bounded step and records an incident before
   acting on it. Proposed fields: incident ID, task ID, step ID, attempt,
   candidate revision/digest, source, error code, effect certainty, timestamps,
   safe evidence digest, disposition, recovery attempt and verification receipt.
   Never publish raw prompts, source secrets, credentials or arbitrary stderr.
2. A project-agnostic pure policy decides a disposition. Classification and
   evidence about external effects must originate in the trusted executor, not
   in an untrusted task payload. The policy cannot grant execution authority.
3. A repair Builder prepares a revised candidate in isolation. For syntax errors
   detected before execution, parse/lint the revised candidate before invoking
   it; retain both attempts and their evidence. F004 black-box and white-box,
   F005 architecture checks and independent evaluation still apply. A revised
   candidate must have new evidence. No repair can alter trust roots or gates.
4. The trusted runner enforces the durable attempt budget, approval and
   idempotency checks, then performs only an authorized bounded action.
   Unknown effects require reconciliation; do not repeat a possible write or
   send. F003/F002 own their transitions. A blocked task must not prevent an
   unrelated, safe task from being scheduled.
5. F006 displays the incident, classification, remediation status, last
   observation and evidence; it is not an execution endpoint.

## First executable increment

- mac_companion/recovery_policy.py exposes a pure decide function and a
  read-only CLI. It emits a versioned JSON recommendation, never executes
  commands or writes task state. Three attempts is the initial trusted
  policy budget; the caller must persist and fence attempts.
- Syntax/validation failure without an uncertain or observed external effect
  recommends a repair candidate with fresh tests. A transient read or
  confirmed non-delivery may recommend a bounded retry after 30/60 seconds.
  Unknown effect or ambiguous delivery always requires reconciliation,
  including after budget exhaustion. Observed effects require verification,
  not repetition. Auth, permission, quota and approval failures do not
  authorize escalation. Unexpected failures require review.
- Unit tests in tests/test_mac_companion_recovery_policy.py exercise decision
  precedence and input validation. External CLI tests in
  tests/blackbox/test_recovery_policy_cli.py exercise recovery outputs and
  invalid input. Both were executed in an isolated Python 3.13.5 environment
  before upload; 9 unit and 4 CLI tests passed. The new files are independently
  discoverable by existing F004 suite patterns; aggregate coverage targets
  and thresholds are unchanged for this candidate.

## F005 Builder review and limits

The candidate is isolated from F003/F002 storage, adapters, network, GUI and
provider-specific tools. Data (fault/effect/attempt), pure decision policy and
execution capability are separate; the CLI is a presentation boundary. No
configuration may expand the policy's authority. No runtime integration or
new dependencies are introduced. The module is currently located in
mac_companion for compatibility with existing test discovery; generic core
extraction remains future work. Independent Evaluator review is blocked
until an authorized separate identity/workspace is available.

The next implementation requires an append-only local incident journal,
trusted typed observations, attempt fencing, a reconciler and an isolated
candidate validator/repair driver. The existing interactive ChatGPT tool
host is outside the Mac runtime's control; this module cannot intercept or
restart that host. Do not describe a recommendation as an executed repair.
Do not describe CI success as a deployed self-healing system.
