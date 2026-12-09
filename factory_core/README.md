# Factory Core v1 — project-agnostic execution kernel

Status: first reusable contract/runtime increment. This is not yet a complete autonomous engineering factory.

## Purpose

Factory Core owns project-neutral task, capability, policy, execution and evidence contracts. Application-specific adapters (M6 EDA first) register capabilities through trusted code. Core must not import EDA libraries, invoke application CLIs, load arbitrary plugins, or contain project-specific data models.

## Current modules

- `contracts.py`: immutable task/project/capability/evidence contracts and canonical JSON hashing.
- `registry.py`: explicit in-process capability registration; no dynamic imports or runtime code loading.
- `policy.py`: fail-closed allowlist, project-type scope, risk and call-budget checks. Default risk is read-only.
- `runtime.py`: synchronous execution with task/context binding and digest evidence.

## Safety properties

- Capability names are namespaced (for example `eda.project.read`, `git.diff.read`, `python.tests.run`).
- Task and policy both have to allow a capability.
- Capability risk must be allowed by policy; default policy only permits `READ_ONLY`.
- Project-specific capabilities can declare supported project types.
- Per-task and policy call budgets are enforced.
- Exceptions are converted to error-class codes; exception messages, local paths and environment values are not placed in evidence.
- Registry only accepts capability instances explicitly constructed by trusted application code. There is no `importlib`, package discovery, shell execution, network access, or plugin self-installation.

## Deliberate limitations

- No authenticated user identity, durable task ledger, distributed lock, cancellation, retry, concurrency scheduler, process sandbox, secrets broker, approval service, update mechanism or remote transport.
- `ExecutionEvidence` is an integrity digest, not a digital signature or proof that the adapter behaved honestly.
- No capability can write project data in the default policy. Write-risk execution requires an `ApprovalGrant` bound to task ID, project ID/revision, exact capability, argument digest, builder, distinct evaluator and distinct approver, plus a trusted `approval_verifier` callback. The grant object is not itself a signature or identity proof; a production ApprovalService and cryptographic verifier are not yet implemented.
- Adapter code is trusted code and must be separately reviewed, versioned and installed. Dynamic third-party plugin loading is intentionally out of scope for v1.
- A first generic `workspace.files.inventory` adapter is available for `software` projects. It lists bounded file metadata only, skips common secret files, excludes build/dependency/VCS folders, does not read file contents, and never follows symlinks.

## Application integration

M6 EDA remains under `m6eda/` and `mac_companion/`. A future `applications/m6_eda/` adapter may wrap verified CLI/MCP operations into Factory Core capabilities. It must not make Core depend on EDA. Other project types should implement the same Capability protocol.

## Tests

Run:

```bash
python3 -m unittest tests.test_factory_core -v
python3 -m unittest discover -s tests -v
```

This includes generic contract/runtime tests plus a read-only software workspace adapter tested against temporary fixture directories. CI run `48363902784` passed 84 tests. It does not claim real EDA integration or autonomous self-evolution.
