# AI Engineering Factory — Final Delivery & Reproduction Index

This document provides the self-contained Node H delivery, architecture, frozen Core baseline, and reproduction index for `jason-xhy/m6-eda-agent`.

## 1. Architecture & Package Map

- **`factory_core/`** (`pyproject.toml` distribution `factory-core`, zero third-party dependencies):
  - `__init__.py`, `task.py`, `workflow.py`, `result.py`, `evaluation.py`, `architecture.py`, `attestation.py`, `semantic.py`, `typed_plan.py`
- **`factory_adapter/`** (domain-neutral documentation-to-approved-tool binding and isolated `0700` workspace runner):
  - `doc_binding.py`, `pilot_runner.py`
- **`m6eda/`** (Pilot 1 — M6 EDA domain models, CLI, named-connectivity checker, and semantic gate):
  - `audit.py`, `cases.py`, `connectivity.py`, `generated.py`, `named_connectivity.py`, `plan.py`, `runtime.py`, `semantic_checker.py`, ...
- **`mac_companion/` & `mac_orchestrator/`** (Runtime A/B, D004 execution guard, sealed results, durable queues, two-stage updater, governed supervisor)
- **`tools/release_steward/`** (Deterministic `UID 504` Ed25519 Release Steward, PR attestation verifier, TCB freeze check, GitHub App CAS auto-merger)

## 2. Frozen `factory_core/*.py` SHA-256 Baseline

All cross-domain pilots and Node G/H verification run against these exact 9 files (`0` diff):

| File | SHA-256 |
|---|---|
| `factory_core/__init__.py` | `94206042fbfdea9064ad2136b39c1d2c47088ad00c0d855327789579ec4518a3` |
| `factory_core/architecture.py` | `cbcf2d01a4d46911aeec7d9158f3a30514558b6992f364415581912935bcd713` |
| `factory_core/attestation.py` | `2539fff18af53422a840a9c6713dee2d618833bf7805540252f1b8fb1dd279be` |
| `factory_core/evaluation.py` | `3f0082992a7e964feb6ec315d791b6d205a49fac02df585ce65ea2dae557032f` |
| `factory_core/result.py` | `872f26a23f4ac125102885b4d75b582d40fc3daed4ba996f3be744034b8ba1c1` |
| `factory_core/semantic.py` | `8cce73b8d6331ce74e0edf31e9495cc01020ac71f95ac6c49a4ed56e4e56ceaa` |
| `factory_core/task.py` | `265ebd176ea2a791d0083a377783809e6b680d27b9df6d80f564bd068fbc0128` |
| `factory_core/typed_plan.py` | `33fa6877ae8179054dff00e8d57f2886fbafc5ac2725644202ccff5f70c76f61` |
| `factory_core/workflow.py` | `da4090f73db6cda3124fe624e62c4d88704783821cc8400f535fbc24f6cb3356` |

## 3. Reproducible Verification Commands

From a clean checkout of `main` (with `coverage` and `requirements-test.txt` / `requirements-updater.txt` / `requirements-mcp.txt` installed, and proxy env vars unset):

```sh
# 1. Blackbox suite (F004)
GITHUB_RUN_ID=900001 python -B scripts/run_iteration_suite.py blackbox

# 2. Whitebox + 31-target coverage gate (F004)
GITHUB_RUN_ID=900002 python -B scripts/run_iteration_suite.py whitebox

# 3. Full unittest discovery (blackbox + whitebox + adapter + governance + Node G soak)
python -B -m unittest discover -s tests -v

# 4. Standalone zero-dependency factory-core wheel verification (in clean venv)
python -m pip wheel --no-deps --no-build-isolation -w dist .
```

## 4. Explicit External Owner-Boundary Items

The following items are intentionally excluded from automated offline tests and remain gated behind explicit Owner authorization and live external credentials/resources:

1. **§6 Live Cloud Transport (`cloud_probe.py`)**: Requires an Owner-approved isolated remote target repository, credentials, payload bounds, and budget.
2. **§8 / §10.2 Live ChatGPT UI Session (Daemon B)**: Requires an Owner-authorized live ChatGPT session and MCP roundtrip (no API fallback).
3. **§7 Private M6 Data & `F006.3`**: Strictly excluded from public fixtures and shared test suites.
4. **§5 Persistent Production Daemon A Deployment**: Requires Owner production trust roots and host deployment approval.
5. **§9 / §10.3 Live Interactive `.eprj3` Extraction**: Beyond the approved public synthetic C snapshot (`examples/synthetic-demo.json`).
