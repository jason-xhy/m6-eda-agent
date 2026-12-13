# Independent Evaluator Handoff — `DEC-032 A` (`dec032a`)

**Date**: 2026-12-13  
**Repository**: `https://github.com/jason-xhy/m6-eda-agent`  
**Task ID**: `dec032a` (Attempt 1)  
**Base Commit (formally accepted `main`)**: `22aa0cce061ed65f8a058c15980b1e472fd2ccca`  
**Candidate Branch**: `validation/dec032a-6cfbc04-builder`  
**Candidate Commit**: `6cfbc045989716a1c2edf9a94ad80737422f22ac`  
**Builder CI Run**: `49050528309` (`Offline tests`, 5/5 `completed/success`: `mcp-contract`, `blackbox-contract`, `test`, `whitebox-coverage`, `updater-contract`)  

---

## 1. Scope & Context

`DEC-032 A` integrates `d2f7078709847591dff5cb6308e6febaaea04aa6` onto formally accepted `main` (`22aa0cce061ed65f8a058c15980b1e472fd2ccca`), aligning the two test expectations from prior self-integration (`b517465c`).

**Note on prior self-evaluation**: Any prior Antigravity same-model self-subagent verdict (Row `194` on `b517465c`) is **only local bounded technical evidence**. The independent evaluator may consult it for context, **must not rely on it**, and must independently verify every behavior below.

### Behaviors in Scope (`6cfbc045989716a1c2edf9a94ad80737422f22ac`)
1. **`publish_ready` / `publish_unknown` first-publish placeholder** (`mac_companion/runner.py`, `mac_companion/cloud_probe.py`, `mac_companion/daemon.py`): Claiming/publishing transitions through `publish_ready` and isolates uncertain/lost-ACK publish outcomes as `publish_unknown`.
2. **Read-only remote byte reconciliation**: Before re-sending `PUT`, read back remote bytes and converge to `published` only on exact match.
3. **Zero extra `PUT` on error/mismatch**: 503 / wrong bytes / invalid base64 produce zero extra `PUT` calls.
4. **Legacy `executed` row reconciliation**: `test_legacy_executed_row_reconciles_without_resending_put` verifies historical `executed` rows reconcile read-only with zero extra `PUT`.
5. **Row 186a symlinked state directory preservation**: Symlinked state directories (e.g. `/var` -> `/private/var`) remain accepted while symlinked result files remain rejected (with status `publish_ready`).

---

## 2. Independent Verification Protocol

Run all verification in a clean isolated workspace:

### 2.1 Fresh Checkout
```bash
git fetch origin validation/dec032a-6cfbc04-builder
git checkout -B eval-dec032a 6cfbc045989716a1c2edf9a94ad80737422f22ac
git rev-parse HEAD
# Expected: 6cfbc045989716a1c2edf9a94ad80737422f22ac
```

### 2.2 Core Invariants (Original 5 `factory_core` Files)
Confirm the 5 original `factory_core` files remain 0 diff vs `22aa0cce061ed65f8a058c15980b1e472fd2ccca` (and `b3df1960`):
```bash
git diff --stat 22aa0cce061ed65f8a058c15980b1e472fd2ccca..HEAD -- \
  factory_core/__init__.py \
  factory_core/evaluation.py \
  factory_core/result.py \
  factory_core/task.py \
  factory_core/workflow.py
# Expected: empty output (0 diff)
```
(Note: `factory_core/` as a whole also has 0 diff between `22aa0cce` and `6cfbc045`.)

### 2.3 Formal F004 Blackbox & Whitebox Suites (Unique `GITHUB_RUN_ID`s)
Unset local proxy variables (`unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY all_proxy`) so `127.0.0.1` loopback health checks are direct, and run with fresh unique `GITHUB_RUN_ID` values:
- `GITHUB_JOB=blackbox-contract GITHUB_RUN_ID=<unique_bb_id> python -m scripts.run_iteration_suite blackbox --output blackbox.json`
- `GITHUB_JOB=whitebox-coverage GITHUB_RUN_ID=<unique_wb_id> python -m scripts.run_iteration_suite whitebox --output whitebox.json --coverage-output coverage.json`
- Also verify blackbox under a non-symlink `TMPDIR` and run `python -m unittest discover -s tests`.

### 2.4 Second Independent GitHub Actions CI Run
Push the exact candidate commit to an evaluator validation branch and verify all 5 `Offline tests` jobs pass:
```bash
git push origin HEAD:refs/heads/validation/dec032a-6cfbc04-evaluator
```

### 2.5 F005 Architecture Review & `statement.bin` Generation
Fill out all 6 F005 dimensions (`separation`, `layering`, `decoupling`, `state_boundaries`, `independence`, `maintainability`) for `dec032a` (`attempt=1`, `base_commit=22aa0cce061ed65f8a058c15980b1e472fd2ccca`, `candidate_commit=6cfbc045989716a1c2edf9a94ad80737422f22ac`).

Run the `evaluator_attestation statement` CLI directly from this candidate checkout:
```bash
python -m mac_companion.evaluator_attestation statement \
  --project-id m6-eda-agent \
  --task-id dec032a \
  --attempt 1 \
  --candidate-commit 6cfbc045989716a1c2edf9a94ad80737422f22ac \
  --evaluator-id <evaluator_id> \
  --evaluator-workspace-id <ws_id> \
  --verdict <passed|changes_requested|rejected> \
  --evidence-file evidence.json \
  --rules-sha256 <sha256_of_AGENTS_md> > statement.bin
```
Deliver `verdict.md`, `evidence.json`, `statement.bin`, F005 JSON, and `SHA256SUMS` (with SHA-256 digests) so the Owner can complete Ed25519 signing in the isolated custody environment.
