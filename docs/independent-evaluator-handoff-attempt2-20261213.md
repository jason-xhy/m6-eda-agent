# Independent Evaluator Handoff — Attempt 2 (`gov-8`)

**Date**: 2026-12-13  
**Repository**: `https://github.com/jason-xhy/m6-eda-agent`  
**Attempt-1 Baseline**: `validation/gov-7-f702f9c-builder` @ `f702f9cac09f354156e6616e369722bb6674bd2e` (Verdict: `changes_requested`, Evaluator CI: `49041855956`, 5/5 `success`)  
**Attempt-2 Candidate Branch**: `validation/gov-8-b1ca41c-builder`  
**Attempt-2 Candidate Commit**: `b1ca41c2a0fb76ce2e8a85bdbaab1ac7f6ce6639`  
**Builder CI Run**: `49043702757` (`Offline tests`, 5/5 `completed/success`: `whitebox-coverage`, `test`, `updater-contract`, `blackbox-contract`, `mcp-contract`)  
**Core Baseline Commit**: `98964580` (5 original `factory_core` files remain 0 diff)

---

## 1. Attempt-1 Findings Disposition (`M-1`..`M-5`, `L-1`/`L-2`/`L-6`/`L-7`)

| ID | Severity | Attempt-1 Finding | Attempt-2 Fix (`b1ca41c2a0fb76ce2e8a85bdbaab1ac7f6ce6639`) | Disposition |
| :--- | :--- | :--- | :--- | :--- |
| `M-1` | Major | `TypedPlanRunner.run_step` / `TypedPlanRunner.run_all` did not fail closed if `check_active()` returned `False` after an attempt revocation | `factory_core/typed_plan.py` & `mac_companion/typed_plan_runner.py` fail closed with `ATTEMPT_INACTIVE` when `check_active()` returns `False` | **Fixed** |
| `M-2` | Major | `architecture_passed` accepted `base_commit == candidate_commit` and all-6 `not_applicable` evaluations | `factory_core/architecture.py` rejects `base_commit == candidate_commit`, requires at least one `"passed"` item, and guards `role`/`verdict` with `isinstance(..., str)` (preventing unhashable TypeError) | **Fixed** (see §2 on `uncovered`) |
| `M-3` | Major | Unapproved/arbitrary deterministic semantic checker IDs could pass `configure_semantic_checkers` / `evaluate_task` | `factory_core/semantic.py` defines `APPROVED_DETERMINISTIC_CHECKERS = frozenset({"synthetic.line_count", "m6eda.named_connectivity"})`; `mac_companion/supervisor.py` enforces `_APPROVED_CHECKERS` in both `configure_semantic_checkers` and `evaluate_task`; `verdict` guarded with `isinstance(..., str)` | **Fixed** |
| `M-4` | Major | Duplicate or previously revoked evaluator public keys could be re-registered on the same project | `mac_companion/supervisor.py` adds `UNIQUE(project_id, public_key)` on `evaluator_keys`, duplicate-pubkey check in `configure_governance_policy`, and revoked/registered pubkey check in `rotate_evaluator_key` | **Fixed** |
| `M-5` | Major | `d004_local.read_local_result` rejected historical valid attempts when `attempt_count` had incremented | `mac_companion/d004_local.py` updates `read_local_result` to allow `1 <= binding.attempt <= task["attempt_count"]` | **Fixed** |
| `L-1` | Minor | `mac_companion/evaluator_attestation.py` duplicated `canonical_json` / imported `supervisor` | Moved stdlib `canonical_json` to `factory_core/attestation.py`; `evaluator_attestation.py` imports from `factory_core.attestation` and removes `supervisor` import | **Fixed** |
| `L-2` | Minor | Semantic checker outputs lacked `checker_version` and strict `str` verdict type guard | `mac_companion/semantic_checkers.py` & `m6eda/semantic_checker.py` include `checker_version` and `isinstance(..., str)` checks | **Fixed** |
| `L-6` | Minor | Semantic checker `inputs` type was not validated before indexing | `mac_companion/semantic_checkers.py` & `m6eda/semantic_checker.py` enforce `isinstance(inputs, dict)` | **Fixed** |
| `L-7` | Minor | `validate_typed_plan` & `TypedPlanRunner` shared mutable `steps` / `validated` dicts with callers/screeners | `factory_core/typed_plan.py` deep-copies `steps` in `validate_typed_plan`; `mac_companion/typed_plan_runner.py` passes `copy.deepcopy(validated)` to `screener` | **Fixed** |

### Note on `L-3`, `L-4`, `L-5`
Low-severity items `L-3`, `L-4`, `L-5` from Attempt 1 were out of scope for the `M-1`..`M-5` rework and remain unchanged unless explicitly noted in `docs/`.

---

## 2. Explicit Design Note on `M-2` (`uncovered` vs `residual_violations`)

Per `AGENTS.md` (lines 44–45):
- `residual_violations` records **blocking** violations and **must be `[]`** for `architecture_passed` to return `True`.
- `uncovered` is a **mandatory non-blocking disclosure list** recording scope or modules not covered by the evaluation.

This distinction is also reflected in Attempt 1's own passing F005 reports (`gov-3.json` and `gov-6.json`), both of which carried verdict `"passed"` with non-empty `uncovered`. Accordingly, Attempt 2 preserves `uncovered` as non-blocking disclosure in `architecture_passed` while closing the two genuine bypasses (`base_commit == candidate_commit` and all-6 `not_applicable`).

---

## 3. Independent Verification Protocol (Attempt 2)

Run all verification in a clean isolated workspace (independent of the builder's working tree):

### 3.1 Fresh Checkout
```bash
git fetch origin validation/gov-8-b1ca41c-builder
git checkout -B eval-gov8-attempt2 b1ca41c2a0fb76ce2e8a85bdbaab1ac7f6ce6639
git rev-parse HEAD
# Expected: b1ca41c2a0fb76ce2e8a85bdbaab1ac7f6ce6639
```

### 3.2 Four Core Invariants
1. **5 original `factory_core` files unchanged vs `98964580`**:
   ```bash
   git diff --stat 98964580..HEAD -- \
     factory_core/__init__.py \
     factory_core/errors.py \
     factory_core/ledger.py \
     factory_core/manifest.py \
     factory_core/runner.py
   # Expected: empty output (0 diff)
   ```
2. **Python 3.9 compatibility**:
   ```bash
   /usr/bin/python3 -c "import factory_core.architecture, factory_core.attestation, factory_core.semantic, factory_core.typed_plan; print('PY39_OK')"
   ```
3. **Evaluator attestation module isolation**:
   Verify `mac_companion/evaluator_attestation.py` does not import `mac_companion.supervisor`.
4. **F005 schema validity**:
   Ensure all F005 reports (`gov-1`..`gov-7`) pass `validate_architecture_report` with `attempt=2`.

### 3.3 Formal F004 Blackbox & Whitebox Suites (Unique `GITHUB_RUN_ID`s)
Run the F004 blackbox and whitebox suites with fresh, unique `GITHUB_RUN_ID` values (e.g. `980105` / `980106`, distinct from builder's `980005` / `980006`):
- Blackbox suite (`run_id` unique) -> expect `status=passed`, `0` failed.
- Whitebox suite (`run_id` unique) -> expect `coverage_gate=true`, `0` failed, `0` skipped.

### 3.4 Second Independent GitHub Actions CI Run
Push the exact candidate commit to an evaluator validation branch and verify all 5 `Offline tests` jobs pass:
```bash
git push origin HEAD:refs/heads/validation/gov-8-b1ca41c-evaluator
```

### 3.5 Adversarial Re-Verification of `M-1`..`M-5` & `L-1`, `L-2`, `L-6`, `L-7`
Re-run the Attempt-1 adversarial probes against `b1ca41c2a0fb76ce2e8a85bdbaab1ac7f6ce6639`:
- `M-1`: Revoke attempt before `TypedPlanRunner.run_step` / `run_all` -> must fail closed with `ATTEMPT_INACTIVE`.
- `M-2`: `architecture_passed` with `base_commit == candidate_commit` -> `False`; all-6 `not_applicable` -> `False`; non-string `role`/`verdict` -> no `TypeError`, returns `False`; non-empty `uncovered` with `residual_violations == []` and valid `passed` item -> `True`.
- `M-3`: Unapproved checker ID in `configure_semantic_checkers` or `evaluate_task` -> rejected; non-string `verdict` -> handled safely without crash.
- `M-4`: Re-registering active or revoked `public_key` via `configure_governance_policy` or `rotate_evaluator_key` -> rejected.
- `M-5`: `read_local_result` for `attempt=1` when `task["attempt_count"] >= 2` -> succeeds within `1 <= binding.attempt <= task["attempt_count"]`.

### 3.6 Attempt-2 F005 JSONs & `statement.bin` Generation
Generate `attempt=2` F005 JSONs (`gov-1.json` .. `gov-7.json`), build `evidence.json`, and generate `statement.bin` using:
```bash
python -m mac_companion.evaluator_attestation statement \
  --project-id <project_id> \
  --task-id <task_id> \
  --attempt 2 \
  --candidate-commit b1ca41c2a0fb76ce2e8a85bdbaab1ac7f6ce6639 \
  --evaluator-id <evaluator_id> \
  --evaluator-workspace-id <ws_id> \
  --verdict <passed|changes_requested|rejected> \
  --evidence-file evidence.json \
  --rules-sha256 <sha256_of_AGENTS_md> > statement.bin
```
If verdict is `passed`, deliver `verdict.md`, `evidence.json`, `statement.bin`, `artifacts/f005/gov-1.json`..`gov-7.json`, and `SHA256SUMS` so the Owner can complete Ed25519 signing in the isolated custody environment.
