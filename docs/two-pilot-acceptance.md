# Row 197: Two-Pilot Cross-Domain Acceptance

This document records the governed two-pilot cross-domain verification of `factory_core` on the identical frozen `factory_core/*.py` SHA-256 baseline.

## Frozen `factory_core/*.py` SHA-256 Baseline

All cross-domain pilots execute against the exact 9-file `factory_core` baseline (`be8eeed6`):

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

## Pilot 1: Public Synthetic M6 EDA

- **Inputs**: `examples/synthetic-demo.json` and a synthetic X1 named-connectivity fixture (`schematic.json` / `pcb.json`).
- **Core + Domain Binding**: `factory_core.typed_plan.validate_typed_plan` + `mac_companion.typed_plan_runner.execute_typed_plan` + `m6eda.semantic_checker.named_connectivity_checker` (`m6eda.named_connectivity` v1) + `mac_companion.supervisor.evaluate_task`.
- **Fail-Closed Defect & Repair Cycle**:
  1. Isolated `0700` workspace is created from source fixtures; source SHA-256 manifest is recorded.
  2. Initial run detects seeded net mismatch (`verdict == "mismatch"`) and `Supervisor.evaluate_task` blocks `passed` (`SupervisorError: semantic mismatch`).
  3. Bounded repair in the isolated workspace fixes the net connectivity defect.
  4. Re-run via `execute_typed_plan` + `named_connectivity_checker` achieves `verdict == "match"`, `both_passed == True`, and `status == "completed"`.
  5. Source SHA-256 manifest remains unchanged.

## Pilot 2: Unseen Synthetic Ordinary Software Project

- **Inputs**: Unseen synthetic Python project with `README.md` / `pyproject.toml` declaring approved `python -m unittest` test command and a seeded bug in application code.
- **Domain Separation**: `m6eda.runtime.execute` rejects the non-EDA project schema, while `factory_adapter.pilot_runner.execute_bound_project_task` binds and executes the project through `factory_core`.
- **Negative Control**: Unapproved shell commands (`curl ... | sh` / `arbitrary_shell`) fail closed with `DocBindingError`.
- **Fail-Closed Defect & Repair Cycle**:
  1. Isolated `0700` workspace is created; source SHA-256 manifest is recorded.
  2. Initial test run fails on the seeded bug (`exit_code != 0`).
  3. Bounded repair updates the isolated workspace file; fresh test run passes (`exit_code == 0`).
  4. `factory_core.result.verify_result_body` and `factory_core.evaluation.iteration_reports` verify `both_passed == True`.
  5. Source SHA-256 manifest remains unchanged.

## Verification

- Blackbox cross-domain proof: `tests/blackbox/test_two_pilot_cross_domain.py`
- Whitebox invariants: `tests/test_two_pilot_invariants.py`
- Frozen `factory_core/*.py` SHA-256 digests are asserted before Pilot 1, between Pilot 1 and Pilot 2, and after Pilot 2.
