# F003 — Attempt fencing (candidate)

Scope: the local F003 state machine, not a distributed lock service. This
candidate addresses stale mutations after a task is reclaimed by the same
Builder identity. It does not install a worker, change the Mac pilot, or
grant a remote session access to the database.

## Contract and acceptance cases

A successful claim returns task_id, builder_id, workspace_id, attempt_count
and lease_until. Builder heartbeat, checkpoint and evaluation submission
now require the exact task_id, builder_id, workspace_id and attempt
(the attempt_count returned by that claim). The attempt is not a secret
or authentication credential. Callers must preserve their original claim
identity, not read the latest attempt from the database to repair a rejection.

The database must match all four fields, running status and an unexpired
lease at the time of mutation. A stale or mismatched mutation is rejected
without changing the current lease, checkpoint, lifecycle, submission or
test-run reservations. The checkpoint and submit checks occur inside the
existing SQLite write transaction; heartbeat uses a conditional atomic
UPDATE. Claim and checkpoint events carry the attempt. No schema migration
is required. Existing callers omitting the new mandatory parameters fail
closed; the existing test callers are migrated. F004 trusted CI and
independent evaluator acceptance remain unchanged.

Black-box cases: two concurrent claims on one DB and task have one winner;
expiry and explicit reconciliation permit a new claim, but the old attempt
cannot renew, save or submit even if Builder and workspace are reused.
Wrong-workspace mutations also fail. Valid current claims still work.
White-box cases: invalid attempts/identity, legacy missing arguments, stale
or expired attempts, transaction rollback, untouched event/evidence tables
and valid submission after rejection. Test reports are synthetic fixtures
for the local state machine, not proof of a real independent CI evaluation.

## F005 scope and remaining trust boundaries

The patch stays within the generic F003 local state/lease interface and
its tests. No adapter, UI, transport, project-specific rules, new packages,
configuration privileges or external execution path is introduced.
The attempt is data bound to the existing local state owner; the
trusted actor identity and workspace registration remain a separate
policy/enforcement problem. Do not expose these local APIs as an
unauthenticated network service. No F004 or F005 requirement is waived.

This candidate cannot stop an old process from changing files, Git refs
or external systems: those effects require resource-level fencing, unique
workspaces, verified commit parent, branch compare-and-swap and
reconciliation. Different ChatGPT devices must use the same authoritative
scheduler via an authenticated interface before they are treated as
coordinated workers. Two independent copies of the SQLite database are
not a global lock. Per-session identity, exclusive workspace ownership,
trusted remote lease issuance and explicit effect reconciliation remain
pending. No independent Evaluator acceptance is claimed.

The candidate is isolated on a separate branch because the original
development branch advanced while other research was in progress.
