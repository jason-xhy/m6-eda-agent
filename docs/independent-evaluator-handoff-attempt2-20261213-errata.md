# Errata — Independent Evaluator Handoff Attempt 2 (`gov-8`)

**Applies to**: `docs/independent-evaluator-handoff-attempt2-20261213.md`  
**Date**: 2026-12-13  
**Candidate**: `validation/gov-8-b1ca41c-builder` @ `b1ca41c2a0fb76ce2e8a85bdbaab1ac7f6ce6639`

This errata records the two non-blocking documentation defects (`D-1`, `D-2`) identified during the Attempt-2 independent evaluation (`verdict: "passed"`):

1. **`D-1` (Original `factory_core` 5-file list in §3.2.1)**:
   - Incorrectly listed: `factory_core/errors.py`, `ledger.py`, `manifest.py`, `runner.py` (which do not exist in the repository).
   - **Correct 5 original `factory_core` files** (verified via `git ls-tree --name-only 98964580 factory_core/`):
     - `factory_core/__init__.py`
     - `factory_core/evaluation.py`
     - `factory_core/result.py`
     - `factory_core/task.py`
     - `factory_core/workflow.py`
   - Verified command (`git diff --stat 98964580 b1ca41c2a0fb76ce2e8a85bdbaab1ac7f6ce6639 -- factory_core/__init__.py factory_core/evaluation.py factory_core/result.py factory_core/task.py factory_core/workflow.py`) produces empty output (0 diff).

2. **`D-2` (Typed-plan runner entrypoint in §1 & §3.5)**:
   - Incorrectly named `TypedPlanRunner.run_step` / `TypedPlanRunner.run_all`.
   - **Correct entrypoint**: `mac_companion/typed_plan_runner.py::execute_typed_plan`.
