# AI Engineering Factory — Product Charter

Status: target product definition. The existing repository is an M6 EDA application prototype plus a separate governance bootstrap; the generic Factory is being extracted incrementally and is not yet production-ready.

## 1. Product goal

AI Engineering Factory is a project-agnostic system that can take a new project from user intent to verified delivery: understand requirements, inspect the project, discover tools and APIs, build or extend adapters, implement changes, run tests, repair failures, independently evaluate results, and deliver traceable artifacts.

**M6 EDA Agent is the first application and validation pilot, not the boundary of the Factory.**

## 2. Product layers

1. **Factory Core** — neutral task, project, capability, policy, runtime and evidence contracts.
2. **Agent Orchestration** — Planner, Spec Writer, Builder, Evaluator, Security Reviewer, Hardware/Domain Validator and Approver.
3. **Execution Infrastructure** — Daemon A, session orchestrator B, isolated worktrees, local tools, remote transport, task ledger, logs and cancellation.
4. **Capability Adapters** — versioned, reviewed integrations for CLI, MCP, APIs, GUI and domain-specific systems.
5. **Project Applications** — M6 EDA, software engineering, data engineering, DevOps, CAD and future domains.

## 3. Four-way separation

- **Capability:** what trusted adapter code can do.
- **Data:** project-neutral snapshots, inputs, outputs and evidence.
- **Policy:** what a task may do, risk ceilings, approvals and budgets.
- **Configuration:** which providers, adapters, models and policies are selected. Configuration must never grant a capability or elevate permissions.

The four concerns must have independent schemas, versioning and hashes. Runtime composition must fail closed when a selected adapter or provider is not installed; no silent mock/synthetic fallback.

## 4. Agent roles and independence

- Planner decomposes intent into bounded tasks.
- Spec Writer freezes objective, scope, risk, acceptance criteria and evidence requirements.
- Builder implements in a dedicated Git worktree.
- Evaluator operates in a separate fresh read-only checkout/sandbox and cannot edit Builder sources.
- Security Reviewer inspects capabilities, dependencies, secrets, boundaries and update mechanisms.
- Domain Validator performs real application-specific acceptance (e.g. real EasyEDA Pro project data for M6 EDA).
- Approver checks independent evidence, trusted CI and explicit human approval.

Builder cannot approve its own work. CI passing is regression evidence, not independent acceptance. No automatic merge/release.

## 5. Self-extension and self-update

The Factory may discover missing capability, research official docs, propose an adapter, generate code and tests, and ask an independent Evaluator to verify it. New code is untrusted until reviewed and installed through a trusted update mechanism.

Daemon A's worker cannot overwrite itself or alter its own trust roots. A separate minimal updater must verify signed immutable artifacts against a locally pinned public key, inspect archive paths, stage into a versioned directory, run tests without project mounts/secrets, obtain required local approval, atomically switch versions, health-check, and roll back. No update signing key may be available to the Builder or runtime agent.

## 6. Daemons

- **A — Local Execution Companion:** exposes a narrow, task-scoped capability surface; executes allowlisted operations; maintains durable evidence and update state. It is not an arbitrary remote shell.
- **B — Chat Session Orchestrator:** receives cloud tasks and creates task-specific ChatGPT conversations using visible UI automation. No OpenAI API model calls, API tokens or API charges. Normal ChatGPT Chat inference usage is permitted. UI automation runs only in the logged-in GUI session with explicit macOS permissions.

A and B are deployment components, not hard-coded project-specific business logic.

## 7. First pilot: M6 EDA

M6 EDA validates the generic system against a real external engineering application:
- discover installed EasyEDA Pro CLI/API and extension interfaces from actual local help;
- create and use only a dedicated public synthetic `.eprj3` demo project;
- extract actual schematic components, pins, PCB components, pads and net mappings;
- version and validate the data converter;
- perform independent schematic/PCB consistency checks;
- later, with explicit approval, develop controlled edits on a disposable copy and verify backup/restore/DRC.

No private M6 Platform design, project, session or data may be used for public demonstration or testing.

## 8. Other applications

The same Core should support unrelated domains by registering reviewed adapters:
- software repositories (Git, language toolchains, tests, package managers);
- data engineering (files, SQL engines, schemas, pipelines);
- DevOps (cloud CLI, deployment plans, observability);
- hardware/CAD/EDA (vendor CLI, MCP and project formats);
- research/document workflows.

Domain logic remains inside applications/adapters. Core stays project-neutral.

## 9. Release and acceptance gates

A Factory release is not accepted merely because its unit tests pass. Acceptance requires:
- clean install/bootstrap on a supported Mac;
- authenticated cloud task transport and replay resistance;
- explicit capability and project isolation;
- independent evaluator evidence bound to exact commit/spec;
- signed updater artifact and fault-injected rollback;
- real M6 EDA pilot evidence;
- a second unrelated project completed end-to-end without changing Core;
- zero OpenAI API model calls or API charges under the chosen ChatGPT UI backend.

## 10. Current status honesty

As of 2026-12-10:
- Factory Core contracts/runtime v1 are implemented on `factory/core-v1`; it now includes a generic read-only software workspace inventory adapter as a second, non-EDA project type, and write-risk capabilities require an argument-bound independent approval grant plus a trusted verifier. CI run `48363902784` passed 82 repository tests.
- Existing M6 EDA code remains application-specific and largely synthetic until the real EDA adapter and real project extraction are built. The software workspace adapter demonstrates a second project type, but has only temporary-directory test evidence, not a real user repository run.
- Daemon A has a foreground private-inbox polling prototype, a read-only MCP source, durable claimed/executed/published ledger states and sanitized result publication. It is not installed or running as a background service.
- D003 now validates canonical Ed25519-signed update manifests and safely stages bounded archives. Activation, supervisor restart, health-check and rollback are not implemented; no production key is pinned.
- Daemon B has a one-shot blank-chat helper; task-specific prompt injection, submission gate and full orchestration are not implemented.
- EasyEDA Pro 4.1.128 Bridge health is verified and API signatures are collected. Two CLI help tasks are queued in the private control repo. No real `.eprj3` project extraction has yet been performed.
