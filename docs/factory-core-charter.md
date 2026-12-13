# AI Engineering Factory — Product Charter

Status: implemented and governed-verified on `main` across two domains (`factory-core` + `factory_adapter` + M6 EDA & synthetic ordinary software pilots); external production deployment, live cloud transport, live ChatGPT UI execution, and private M6 data remain separately gated.

## 1. Product definition

**AI Engineering Factory is the general-purpose autonomous engineering platform. M6 EDA Agent is its first application, not the boundary of the platform.**

A user supplies a goal, constraints, resources, authorization boundaries, and acceptance criteria. The Factory plans work, selects capabilities, builds in isolated workspaces, evaluates independently, requests approval for privileged actions, and delivers auditable artifacts.

The Factory must not assume EDA, a particular CAD tool, programming language, cloud, model provider, operating system, or repository host.

## 2. Architecture layers

### Factory Core
- Task intake and canonical task schema.
- Planner and specification generation.
- Workflow/state-machine orchestration.
- Builder assignment and isolated worktree/workspace lifecycle.
- Independent Evaluator and Security Reviewer.
- Evidence collection, acceptance gates, and artifact delivery.
- Approval and policy enforcement.
- Audit trail, retries, cancellation, recovery, and cost/usage controls.

### Agent Runtime
- Daemon A: local capability execution, environment inspection, durable task processing, updater client, health reporting.
- Daemon B: ChatGPT UI session orchestration under the user's no-API-token/no-API-charge policy.
- Session/task correlation, message delivery state, and cloud inbox/outbox.
- No automatic switch to OpenAI API, Work, or Codex when Chat quota is exhausted.

### Capability Adapters
Pluggable integrations selected by project configuration, not embedded in Factory Core:
- CLI and process adapters.
- MCP client/server adapters.
- GUI/accessibility adapters.
- Repository and source-control adapters.
- EDA/CAD adapters.
- Data, database, cloud, test, build, and deployment adapters.

A generated capability is not trusted merely because an agent wrote it. It needs a schema, permission declaration, tests, provenance, and independent evaluator approval before registration.

### Project Applications
Each application supplies domain-specific data models, workflows, validation rules, adapters, and acceptance criteria. M6 EDA is the pilot. Future software, data engineering, DevOps, CAD, research, and other projects should reuse the same core without adding domain-specific assumptions to it.

## 3. Four-way separation

Retain and generalize the existing separation:
1. **Capability:** what tools and operations exist; code-enforced allowlist.
2. **Data:** project data, normalized representations, evidence and artifacts.
3. **Policy:** permissions, approvals, limits, trust, and acceptance rules.
4. **Configuration:** chooses providers/adapters/policies but cannot expand permissions.

Configuration must never dynamically import arbitrary code or grant new privileges.

## 4. Engineering workflow

USER GOAL → TASK INTAKE / POLICY CHECK → PLANNER → SPEC WRITER / ACCEPTANCE CRITERIA → BUILDER (isolated worktree) → TESTS / EVALUATOR (independent, read-only) → SECURITY REVIEW → APPROVER (human where required) → CONTROLLED DELIVERY → AUDIT / NEXT TASK.

Builder and Evaluator must be separate identities/workspaces. Evaluator cannot modify source. No developer self-approval. Merge, release, production deployment, private-data access, and destructive actions require separate policy gates.

## 5. Self-improvement and updater trust

The Factory may research documentation, propose new adapters, generate patches, run tests, and prepare a new runtime version. It cannot rewrite its own trust roots, signer keys, policy engine, or approval gates.

Daemon A updates through a separately installed updater with:
- pinned signing trust root;
- signed versioned manifest and artifact digest;
- platform/version compatibility checks;
- safe archive/path validation;
- isolated staging and tests;
- atomic activation;
- health check and rollback;
- append-only update audit.

A generated updater change must be independently evaluated and locally approved before replacing the updater itself. No untrusted cloud task may activate arbitrary code.

## 6. Reliability requirements

All cloud and local messaging uses durable queues, unique message/task IDs, payload digests, explicit receipts, bounded retries, and replay protection.

- Definite non-delivery may be retried with backoff.
- Ambiguous delivery is quarantined and reconciled; never blindly resend.
- Local task execution is idempotent and separated from result publication.
- A result is persisted locally before cloud upload.
- GitHub write ambiguity is resolved by reading back the exact path and comparing bytes.
- ChatGPT UI send ambiguity is resolved by inspecting the intended conversation before any retry.
- ChatGPT platform outages, quota exhaustion, and account restrictions are detected/reported, not bypassed.

## 7. Project isolation

Every project/task gets an explicit repository and branch allowlist, isolated worktree/workspace, task-scoped tool permissions, project-specific data boundaries, independent evidence/result directory, and cleanup/retention policy.

No private M6 Platform project data may be used for the public M6 EDA pilot or shared test fixtures.

## 8. Model and billing policy

The current deployment requirement is:
- zero OpenAI API model tokens and zero API charges;
- normal ChatGPT Chat inference quota is permitted for authorized tasks;
- session creation uses visible local ChatGPT UI automation;
- no silent fallback to API, Work, or Codex;
- tasks remain queued when Chat quota or authentication is unavailable.

The architecture should keep the model/session backend replaceable, but a backend cannot be activated without explicit user policy and billing approval.

## 9. Current implementation reality

Already implemented, independently evaluated, and merged to `main` under F004 + F005 + Ed25519 attestation:
- `factory_core/` zero-dependency standalone package (`pyproject.toml` `factory-core`, 9 stdlib-only modules covering task intake, workflow, result binding, evaluation, architecture F005, attestation, semantic gate, and fail-closed typed plans).
- `factory_adapter/` domain-neutral project-documentation-to-approved-tool binding and isolated `0700` workspace runner.
- M6 EDA offline audit/planning prototype, C-sample conversion, X1 named-connectivity semantic checker (`m6eda.named_connectivity` v1), and `typed_plan` execution.
- Two-pilot cross-domain acceptance (`m6eda` Pilot 1 + unseen synthetic ordinary software Pilot 2) on the identical frozen `factory_core` SHA-256 baseline (`docs/two-pilot-acceptance.md`).
- Mac Companion durable local SQLite task ledger, D004 execution guard/sealed evidence, symlink-safe `cloud_probe` durability (`DEC-032 A`), Daemon B local queue/reconciliation (`DEC-032 B` + §8), and isolated two-stage signed updater activation/health-check/rollback (`DEC-031` + `DEC-034`).
- Governed engineering pipeline (`gov-1`..`gov-10`): F005 machine gates, Ed25519 evaluator attestation, evidence invalidation propagation, key rotation/revocation, mid-run attempt revocation, `UID 504` deterministic Release Steward, and GitHub App CAS auto-merge (`docs/unattended-merge.md`).

Remaining external Owner-boundary / deployment items (not bypassed in offline tests):
- Persistent production installation of Daemon A (`launchd`) and production trust roots.
- Live external GitHub cloud inbox/outbox target repository & budget authorization (`§6`).
- Live interactive ChatGPT UI prompt submission/reconciliation and MCP roundtrip (`§8`, `§10.2`).
- Live interactive EasyEDA `.eprj3` extraction & headless validation completed on `JLCEDA Pro 4.1.128.eafc08c8` (`m6eda/lceda_cli.py`, `examples/eprj3/case1..case3`, `docs/eprj3-live-acceptance.md`).
- Private M6 platform data and `F006.3` (`§7`).

A design, mock, or CI contract test is not a deployed production runtime feature.

## 10. Extraction roadmap

1. Stabilize A's durable task execution, cloud transport, recovery, and updater.
2. Complete B's ChatGPT UI session lifecycle and F002 message-delivery integration.
3. Complete real read-only EDA adapter using the public synthetic .eprj3 demo.
4. Extract generic task schemas, capability registry, policy engine, evidence model, workflow engine, and evaluator contracts from M6-specific code.
5. Move generic components into a separate Factory Core package/repository only after clear boundaries and regression tests exist.
6. Build a second unrelated pilot (ordinary software project) to prove domain independence.
7. Run independent security review and fault-injection/soak tests before persistent deployment.
8. Preserve M6 EDA as a regression pilot while Factory Core evolves.

## 11. Success criteria

The Factory is general-purpose only when it can accept a previously unseen project, discover its documented toolchain, create an isolated environment, implement a bounded feature, run reproducible tests, repair failures, obtain independent evaluation, and deliver auditable results without project-specific changes to the core.

No claim of universal capability is made until at least two materially different project domains pass the same core acceptance contract.


## 12. Testing quality gates

Every project must include requirements-driven black-box tests and implementation-driven white-box tests, with separately recorded evidence for the same candidate revision. The independent Evaluator reviews test selection, failures, skips, coverage gaps, and real-environment acceptance; Builder cannot self-approve. Runtime changes also require fault injection and regression tests. See [F004 — Factory Testing](factory-testing.md). Initial executable CI gates apply to the runtime pilot; not all project adapters are covered yet.


Every iteration, including bug fixes, rework after a failed evaluation, adapter changes and self-update candidates, requires a fresh black-box and white-box test cycle before moving to the next iteration or unlocking a dependent task. A final project acceptance run adds evidence; it does not replace iteration-level testing.
