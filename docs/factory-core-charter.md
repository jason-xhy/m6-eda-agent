# AI Engineering Factory — Product Charter

Status: target architecture and extraction plan. A reusable, project-agnostic Factory Core has not yet been extracted or independently validated.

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

Already present in this repository (verify per commit before reuse):
- M6 EDA offline audit/planning prototype.
- Mac Companion one-shot and foreground polling source.
- Private GitHub inbox/outbox transport and local SQLite task ledger.
- Read-only local MCP service source.
- Signed updater manifest validation and updater contract tests; full production activation lifecycle remains gated.
- Daemon B task manifest/registry and blank ChatGPT New Chat UI helper.
- F002 durable delivery queue and transient GET retry; queue not yet wired to B's actual prompt sender.

Not yet demonstrated end to end:
- Persistent, approved installation of Daemon A.
- Fully autonomous Daemon A self-update and rollback on Mac.
- ChatGPT prompt submission/reconciliation in B.
- A/B task session orchestration and MCP tool use inside a newly created ChatGPT conversation.
- Real .eprj3 extraction and schematic/PCB consistency acceptance.
- A second, non-EDA application built by the same Factory Core.

A design, mock, or CI contract test is not a deployed runtime feature.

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
