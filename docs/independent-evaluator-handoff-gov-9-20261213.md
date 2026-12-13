# Independent Evaluator Handoff — `gov-9` Release Steward

**Date**: 2026-12-13  
**Repository**: `https://github.com/jason-xhy/m6-eda-agent`  
**Task ID**: `gov-9` (Attempt 1)  
**Base Commit (formally accepted `main`)**: `22aa0cce061ed65f8a058c15980b1e472fd2ccca`  
**Candidate Branch**: `validation/gov-9-1016c27-builder`  
**Candidate Commit**: `1016c2761ca5dd3ba2016a0230279a3acfe8b6a1`  
**Builder CI Run**: `49053829623` (`Offline tests`, 5/5 `completed/success`: `mcp-contract`, `blackbox-contract`, `test`, `updater-contract`, `whitebox-coverage`)  

---

## 1. Security Review Scope

The Release Steward (`tools/release_steward/steward.py`) is a trust-root component that automates Ed25519 signing under the isolated `factory-evaluator` account (`UID 504`). It **must** pass independent security and functional evaluation before installation.

**Files in Scope**:
- `tools/release_steward/steward.py`
- `tools/release_steward/install.sh`
- `tools/release_steward/uninstall.sh`
- `docs/release-steward.md`
- `tests/test_release_steward.py`

**Constraint**: The evaluator **must NOT** run `install.sh` with `sudo`. Review `install.sh` statically.

---

## 2. Independent Verification Protocol

### 2.1 Fresh Checkout & Core Invariants
```bash
git fetch origin validation/gov-9-1016c27-builder
git checkout -B eval-gov9 1016c2761ca5dd3ba2016a0230279a3acfe8b6a1
git rev-parse HEAD
# Expected: 1016c2761ca5dd3ba2016a0230279a3acfe8b6a1
```
Verify the 5 original `factory_core` files remain 0 diff vs `22aa0cce061ed65f8a058c15980b1e472fd2ccca`:
```bash
git diff --stat 22aa0cce061ed65f8a058c15980b1e472fd2ccca..HEAD -- \
  factory_core/__init__.py \
  factory_core/evaluation.py \
  factory_core/result.py \
  factory_core/task.py \
  factory_core/workflow.py
# Expected: empty output (0 diff)
```

### 2.2 Python 3.9 Compatibility & Static Script Checks
```bash
/usr/bin/python3 -m py_compile tools/release_steward/steward.py
/usr/bin/python3 tools/release_steward/steward.py --help
bash -n tools/release_steward/install.sh tools/release_steward/uninstall.sh
```

### 2.3 Adversarial Gate Probes (`C1`–`C7`) & Real-Crypto Self-Verify
Independently probe every policy gate in `tools/release_steward/steward.py`:
- **`C1` (`STATEMENT_FORMAT`)**: Non-canonical JSON bytes, `attempt=True` (bool), non-`"passed"` verdict, `rules_sha256` not in allowlist, symlinked request file.
- **`C2` (`EVIDENCE_HASH`)**: Tampered `evidence.json` rejected with `EVIDENCE_HASH`.
- **`C3` (`CI_RUNS`)**: Same `builder_run_id == evaluator_run_id`, wrong `head_sha`, branch slug mismatch (`-builder` vs `-evaluator`), `evaluator.created_at <= builder.created_at`, failed required job.
- **`C4` (`MAIN_ANCESTRY`)**: `/compare/main...{candidate}` returning `behind` or `diverged` rejected with `MAIN_ANCESTRY`.
- **`C5` (`EVALUATOR_ID`)**: Denylisted or non-matching `evaluator_id` rejected with `EVALUATOR_ID`.
- **`C6` (`REPLAY`)**: Same `(project, task, attempt)` with identical `statement_sha256` re-emits idempotently; different `statement_sha256` rejected with `REPLAY_CONFLICT`.
- **`C7` (`VETO_WINDOW`)**: Veto marker (`veto/ALL` or `veto/<request>`) rejected with `VETOED`; window not elapsed stays `pending_veto_window` without signing.
- **Network Errors**: Transient network/API error returns `deferred` and never signs.
- **Real OpenSSL Ed25519**: Verify `test_real_openssl_sign_and_self_verify` signs and self-verifies using an ephemeral Ed25519 key.

### 2.4 Security & Threat Model Review (`install.sh` + `R1`–`R3`)
1. Review `install.sh` permissions statically:
   - App dir (`FactoryReleaseSteward`): `root:wheel`, `0755` dir / `0644` `steward.py`;
   - `config.json`: `root:wheel`, `0644`;
   - `steward-state`: `factory-evaluator`, `0700`;
   - `veto` dir: `root:wheel`, `1777` (sticky, veto can only block);
   - LaunchDaemon plist: `UserName = factory-evaluator`.
2. **Adversarial Threat Hunt**: Explicitly look for any way a compromised Builder (`UID 501`, same GitHub account) could trick the steward into signing something it shouldn't, and judge whether the `R1`–`R3` disclosures in `docs/release-steward.md` are accurate and complete.

### 2.5 Formal F004 Suites & Second Independent CI
Unset proxy variables (`unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY all_proxy`) and run with fresh unique `GITHUB_RUN_ID`s:
- `GITHUB_JOB=blackbox-contract GITHUB_RUN_ID=<unique_bb_id> python -m scripts.run_iteration_suite blackbox --output blackbox.json`
- `GITHUB_JOB=whitebox-coverage GITHUB_RUN_ID=<unique_wb_id> python -m scripts.run_iteration_suite whitebox --output whitebox.json --coverage-output coverage.json`
- `python -m unittest discover -s tests`

Push to trigger the second independent CI run:
```bash
git push origin HEAD:refs/heads/validation/gov-9-1016c27-evaluator
```

### 2.6 F005 Architecture Review & `statement.bin`
Fill out all 6 F005 dimensions (`separation`, `layering`, `decoupling`, `state_boundaries`, `independence`, `maintainability`) for `gov-9` (`attempt=1`, `base_commit=22aa0cce061ed65f8a058c15980b1e472fd2ccca`, `candidate_commit=1016c2761ca5dd3ba2016a0230279a3acfe8b6a1`) and generate `statement.bin`:
```bash
python -m mac_companion.evaluator_attestation statement \
  --project-id m6-eda-agent \
  --task-id gov-9 \
  --attempt 1 \
  --candidate-commit 1016c2761ca5dd3ba2016a0230279a3acfe8b6a1 \
  --evaluator-id <evaluator_id> \
  --evaluator-workspace-id <ws_id> \
  --verdict <passed|changes_requested|rejected> \
  --evidence-file evidence.json \
  --rules-sha256 <sha256_of_AGENTS_md> > statement.bin
```
Deliver `verdict.md`, `evidence.json`, `statement.bin`, F005 JSON, and `SHA256SUMS` (with SHA-256 digests).
