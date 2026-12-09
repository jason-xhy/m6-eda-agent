# Factory Core migration plan

## Current code classification

| Existing code | Intended ownership | Notes |
|---|---|---|
| `m6eda/model.py`, `snapshot.py` | M6 EDA application data adapter | EDA-specific normalized data; do not move into Core |
| `m6eda/audit.py`, `connectivity.py`, `plan.py` | M6 EDA application capabilities | Domain rules stay in M6 app |
| `m6eda/capabilities.py` | M6 EDA capability adapter | Later wrap through the generic Capability protocol |
| `m6eda/agent.py` | Candidate orchestration logic | Keep current behavior until generic runtime parity tests exist |
| `m6eda/policy.py`, `config.py` | Application policy/config adapters | Map to Core policy/config contracts; do not delete yet |
| `mac_companion/*` | Local execution infrastructure | Daemon A implementation, not Factory Core |
| `mac_orchestrator/*` | Session orchestration infrastructure | Daemon B implementation, not Factory Core |
| `factory/*` | Governance bootstrap | Existing F001 PR remains separate and unmerged |
| `factory_core/*` | Project-neutral execution kernel | New reusable contract/runtime layer |

## Migration phases

1. Add project-neutral task, project, capability and evidence contracts.
2. Add explicit capability registry and fail-closed read-only policy.
3. Build a compatibility adapter for existing M6 EDA capabilities without changing their behavior.
4. Add generic task ledger, cancellation, concurrency control and audit transport.
5. Move trusted agent orchestration behind Core interfaces only after behavior-preserving tests.
6. Add signed updater/bootstrap independent from worker.
7. Add a second unrelated application (e.g. a read-only software repository audit) and verify Core reuse without modifying Core code.

Do not bulk-move existing M6 modules. Do not turn application data schemas into universal abstractions prematurely. Keep F001 governance PR and H001 hardware validation independent.


## Initial Core v1 evidence

Commit: `caddb87355d4c18216be3a03c9aa0f5c4fd34398` (branch `factory/core-v1`).

The initial project-neutral contracts, explicit capability registry, fail-closed read-only policy and synchronous runtime are implemented. CI run `48355329140` passed 71 tests. This is a first kernel increment, not a production autonomous Factory. No integration with Mac Companion or M6 EDA runtime has been merged into Core yet.


## Second project-type adapter

A generic `workspace.files.inventory` capability is implemented in `factory_core/adapters/workspace.py`. It is scoped by `ProjectDescriptor.root` and `ExecutionContext.workspace_root`, refuses scope escapes and symlinks, excludes common secret files and VCS/dependency directories, and returns bounded file metadata without reading file contents.

CI run `48362670030` passed 76 tests. This demonstrates that a non-EDA software project can use the same Core runtime without importing M6 EDA logic. It is still fixture-based validation; a real repository pilot remains a separate acceptance step.


## Independent write approval gate

Factory Core now models a write approval as an `ApprovalGrant` bound to task, project revision, capability name, exact argument digest, builder identity, distinct evaluator identity, distinct approver identity and expiry. `ExecutionPolicy` denies write-risk capabilities unless an application supplies a trusted `approval_verifier` callback and the grant matches the current invocation exactly.

The default policy remains read-only. The grant is not a cryptographic signature or identity assertion by itself; production identity/authentication, evaluator attestation and signed approval transport remain to be implemented. CI run `48363902784` passed 84 tests.


The approval-gate hardening CI run `48364242473` passed 84 tests. Approval verifier exceptions and non-true responses fail closed; write grants are bound to exact arguments and project revision.
