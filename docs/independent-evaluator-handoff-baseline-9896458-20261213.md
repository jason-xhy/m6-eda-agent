# Independent Evaluator Handoff — Baseline Package (`baseline-9896458`)

**Date**: 2026-12-13  
**Repository**: `https://github.com/jason-xhy/m6-eda-agent`  
**Task ID**: `baseline-98964580` (Attempt 1)  
**Base Commit (last formally accepted ancestor)**: `9f9bc8498d5f7d6e4ee982f496ae631d57279a56` (Row 184, named independent evaluator + Supervision 30; along with merged formally accepted tips `371419b3` [Row 182, bounded], `ec1e0274` [Row 180], `dd73c13c` [Row 160])  
**Candidate Branch**: `validation/baseline-9896458-builder`  
**Candidate Commit**: `9896458068d66f33046842233b549b2e9cf0cede`  
**Builder CI Run**: `49046451219` (`Offline tests`, 5/5 `completed/success`: `test`, `whitebox-coverage`, `updater-contract`, `mcp-contract`, `blackbox-contract`)  
**Governance CLI Reference Commit**: `b1ca41c2a0fb76ce2e8a85bdbaab1ac7f6ce6639` (`validation/gov-8-b1ca41c-builder`, formally accepted Attempt-2 `gov-8`)

---

## 1. Scope & Lineage Context

Why this evaluation is required before advancing `main`:
- Although `gov-8` (`b1ca41c2a0fb76ce2e8a85bdbaab1ac7f6ce6639`) passed governed Attempt-2 acceptance, `gov-8` only covered the governance delta (`98964580..b1ca41c2`).
- Its parent `9896458068d66f33046842233b549b2e9cf0cede` contains unaccepted / reopened work between `9f9bc849` (and `b3df196`) and `98964580`.
- Prior Antigravity same-model self-subagent verdicts (Rows `186a`, `188`, `192`, `193`) are **only local bounded technical evidence**: the independent evaluator may consult them for context, **must not rely on them**, and must independently verify every target below.

### 1.1 Per-Package Review Targets in Scope (`98964580`)
1. **`DEC-031`** (`229b729451af9d54e7645b5feff9ad29c8a95876` / `82785162a07da8489b5b908b3a698b4728ee4d23`, reopened per Rows 52 & 196): Release-version signing/staging & updater activation/rollback behavior.
2. **`DEC-032 B`** (`eb16c9a1971d9f709bc30116487c98d2fd7a3abf`, reopened per Rows 52 & 196): Locally bound bootstrap reconciliation (`local_target`) from exact receiver evidence and §8 `availability` guard integration (`98964580`).
3. **`DEC-034`** (`9da3f890` / `f201d503f28c29a7851ae9f46129df960031e93e`, reopened per Rows 52 & 196) & **§5 Two-Stage Updater Integration** (`371419b3a011b2c60c2d57d03e5def6c6cc5479d` + `6d79a169574be4319f56c172ca933e0ddb50e2c8`, noting `371419b3` Row 182 acceptance was bounded to the stage-boundary interruption window).
4. **Row `186a` Symlinked State Directory Fix** (`124098e7bc3c07e9c97f759c32d48e5ce71c5f4b`, `mac_companion/cloud_probe.py`): Accept executed results under symlinked state directories (e.g. macOS `/var` -> `/private/var`) while preserving symlink-file rejection and schema/hash checks.
5. **Row `188` Core Isolation & Cross-Domain Verification** (at `124098e7` / `98964580`): Verify `factory_core/` has zero upward imports and `m6eda.runtime.execute` rejects non-EDA configs while `factory_core` supports non-EDA callers under caller-supplied adapters.

### 1.2 Explicit Exclusions (Do NOT Evaluate Here)
- **`DEC-032 A`** (`d2f7078709847591dff5cb6308e6febaaea04aa6` / `b517465c06388cedd78a2276cc7852d3291ae6da`): Frozen unaccepted candidate per Q4; will be evaluated in a separate later package.
- **`core-pkg`** (`f63348dde63682217ac47f22fa45bbbfb74d0765`): Separate later package.

---

## 2. Independent Verification Protocol

Run all verification in a clean isolated workspace:

### 2.1 Fresh Checkout
```bash
git fetch origin validation/baseline-9896458-builder
git checkout -B eval-baseline-9896458 9896458068d66f33046842233b549b2e9cf0cede
git rev-parse HEAD
# Expected: 9896458068d66f33046842233b549b2e9cf0cede
```

### 2.2 Core Invariants (Corrected Original 5 `factory_core` Files)
1. **5 original `factory_core` files unchanged vs `b3df19603652a5036f12fc4b9e73c9b22a763c9d` and `9f9bc8498d5f7d6e4ee982f496ae631d57279a56`**:
   ```bash
   git diff --stat b3df19603652a5036f12fc4b9e73c9b22a763c9d..HEAD -- \
     factory_core/__init__.py \
     factory_core/evaluation.py \
     factory_core/result.py \
     factory_core/task.py \
     factory_core/workflow.py
   # Expected: empty output (0 diff)
   ```
2. **Core isolation**: Confirm `factory_core/` has zero upward imports (`mac_companion`, `mac_orchestrator`, `m6eda`) and imports cleanly with `/usr/bin/python3` (stdlib only).

### 2.3 Formal F004 Blackbox & Whitebox Suites (Unique `GITHUB_RUN_ID`s)
Run the F004 blackbox and whitebox suites on `9896458068d66f33046842233b549b2e9cf0cede` with fresh, unique `GITHUB_RUN_ID` values (and verify `coverage_gate=true` and `19` required targets):
- `GITHUB_RUN_ID=<unique_bb_id> python -m scripts.run_iteration_suite blackbox --output blackbox.json`
- `GITHUB_RUN_ID=<unique_wb_id> python -m scripts.run_iteration_suite whitebox --output whitebox.json --coverage-output coverage.json`

### 2.4 Second Independent GitHub Actions CI Run
Push the exact candidate commit to an evaluator validation branch and verify all 5 `Offline tests` jobs pass:
```bash
git push origin HEAD:refs/heads/validation/baseline-9896458-evaluator
```

### 2.5 F005 Architecture Review (Per Package)
Fill out all 6 F005 dimensions (`separation`, `layering`, `decoupling`, `state_boundaries`, `independence`, `maintainability`) for each target package (`DEC-031`, `DEC-032 B`, `DEC-034`, `186a`, `Row 188`, `98964580` integration) using `attempt=1` and `base_commit=9f9bc8498d5f7d6e4ee982f496ae631d57279a56`, `candidate_commit=9896458068d66f33046842233b549b2e9cf0cede`.

### 2.6 `evidence.json` & `statement.bin` Generation (via `b1ca41c2` Checkout)
Because `9896458068d66f33046842233b549b2e9cf0cede` predates `mac_companion/evaluator_attestation.py`, run the `evaluator_attestation statement` CLI from a separate checkout (or `PYTHONPATH`) of the accepted `gov-8` commit `b1ca41c2a0fb76ce2e8a85bdbaab1ac7f6ce6639` (`validation/gov-8-b1ca41c-builder`):
```bash
python -m mac_companion.evaluator_attestation statement \
  --project-id m6-eda-agent \
  --task-id baseline-98964580 \
  --attempt 1 \
  --candidate-commit 9896458068d66f33046842233b549b2e9cf0cede \
  --evaluator-id <evaluator_id> \
  --evaluator-workspace-id <ws_id> \
  --verdict <passed|changes_requested|rejected> \
  --evidence-file evidence.json \
  --rules-sha256 <sha256_of_AGENTS_md> > statement.bin
```
Deliver `verdict.md`, `evidence.json`, `statement.bin`, F005 JSONs, and `SHA256SUMS` (with SHA-256 digests) so the Owner can complete Ed25519 signing in the isolated custody environment.
