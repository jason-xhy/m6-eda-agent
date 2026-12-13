# Independent Evaluator Handoff — `gov-10` Unattended PR Attestation & Auto-Merge (Phase 2)

**Date**: 2026-12-13  
**Repository**: `https://github.com/jason-xhy/m6-eda-agent`  
**Task ID**: `gov-10` (Attempt 1)  
**Base Commit (`main`)**: `be8eeed645998cf1867c4038e957972fd7533040`  
**Candidate Branch**: `validation/gov-10-2a0835c-builder`  
**Candidate Commit**: `2a0835c39ca1fc82de2434cc14e1f5371f5d4e5c`  
**Builder CI Run**: `49061532500` (`Offline tests`, 5/5 `completed/success`: `test`, `blackbox-contract`, `whitebox-coverage`, `updater-contract`, `mcp-contract`; all 5 `PRAttestationAndMergeTests` ran on Ubuntu CI)

---

## 1. Security & Functional Scope

`gov-10` implements Phase 2 of the unattended release pipeline without modifying `factory_core/`, `.github/workflows/test.yml`, `tools/release_steward/steward.py`, or `AGENTS.md`:

- `tools/release_steward/verify_pr_attestation.py`: PR-side attestation verifier (`P1`–`P4` + `TCB_MODIFIED` freeze) pinning the production Ed25519 public key and computing `rules_sha256` from `AGENTS.md` on `main`.
- `tools/release_steward/github_app_merge.py`: Defense-in-depth re-verification + RS256 GitHub App JWT (`0600` `O_NOFOLLOW | O_EXCL` temp PEM) + scoped installation token (`contents: write`, `pull_requests: write`) + atomic CAS `sha` PR merge.
- `tools/release_steward/submit_request.py`: Local `stage` (atomic `O_NOFOLLOW` copy into steward inbox) and `format-pr-body` (Ed25519-verified `factory-release-attestation-v1` fenced JSON emitter).
- `.github/workflows/attestation-merge.yml`: `pull_request_target` workflow on `main` checking out `base.sha` with `persist-credentials: false`, zero `${{ ... }}` interpolation in `run:`, and `release-steward-merger` protected environment for `auto-merge`.
- `docs/unattended-merge.md` & `tests/test_pr_attestation_and_merge.py`.

---

## 2. Independent Verification Protocol

### 2.1 Fresh Checkout & Protected Files Invariant
```bash
git fetch origin validation/gov-10-2a0835c-builder
git checkout -B eval-gov10 2a0835c39ca1fc82de2434cc14e1f5371f5d4e5c
git rev-parse HEAD
# Expected: 2a0835c39ca1fc82de2434cc14e1f5371f5d4e5c
git diff --stat be8eeed645998cf1867c4038e957972fd7533040..HEAD -- \
  factory_core/ \
  .github/workflows/test.yml \
  tools/release_steward/steward.py \
  AGENTS.md
# Expected: empty output (0 diff)
```

### 2.2 Python 3.9 Compatibility & Static Workflow Audit
- Run `/usr/bin/python3 -m py_compile` on `verify_pr_attestation.py`, `github_app_merge.py`, `submit_request.py`, and `/usr/bin/python3 -m unittest tests.test_pr_attestation_and_merge -v`.
- Audit `.github/workflows/attestation-merge.yml` for `pull_request_target` safety:
  - Checks out `github.event.pull_request.base.sha` only (never `head.sha`);
  - `persist-credentials: false`;
  - All `github.event.pull_request.*` inputs passed strictly via `env:` (no `${{ ... }}` inside `run:`);
  - `auto-merge` gated on `needs: [attestation-verify]`, `head.repo.full_name == github.repository`, `draft == false`, and `environment: release-steward-merger`.

### 2.3 Adversarial Probes (`P1`–`P4`, TCB Freeze, RSA JWT & CAS Merge)
Independently probe:
- `P1`: Fork PR, base != `main`, branch slug mismatch, `PR_HEAD_SHA != candidate_commit`.
- `P2`: `NaN` in PR body, `>65536` byte body, multiple/zero `factory-release-attestation-v1` blocks, tampered statement, wrong `AGENTS.md` `rules_sha256`, invalid Ed25519 signature.
- `P3`: Non-`Offline tests` workflow, `evaluator.created_at <= builder.created_at`, failed required job, duplicate run IDs.
- `P4` & `TCB_MODIFIED`: Direct touch OR rename from `AGENTS.md`, `.github/**`, or `tools/release_steward/**`; `>=300` file compare truncation; `behind`/`diverged` compare status; `.github/workflows` directory listing mismatch vs `main`.
- **Merge & Submit**: Real RSA-2048 OpenSSL JWT signing/verification, `PUT /pulls/{n}/merge` CAS `sha` payload, defense-in-depth abort before `PUT /merge`, and `submit_request.py` `stage` + `format-pr-body` round-trip.

### 2.4 Formal F004 Suites & Second Independent CI
Unset proxy variables (`unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY all_proxy`) and run with fresh unique `GITHUB_RUN_ID`s:
- `GITHUB_JOB=blackbox-contract GITHUB_RUN_ID=<unique_bb_id> python -m scripts.run_iteration_suite blackbox --output blackbox.json` (plus non-symlink `TMPDIR` run)
- `GITHUB_JOB=whitebox-coverage GITHUB_RUN_ID=<unique_wb_id> python -m scripts.run_iteration_suite whitebox --output whitebox.json --coverage-output coverage.json`
- `python -m unittest discover -s tests`

Push to trigger the second independent CI run:
```bash
git push origin HEAD:refs/heads/validation/gov-10-2a0835c-evaluator
```

### 2.5 F005 Architecture Review & `statement.bin` (`attempt=1`)
Fill out all 6 F005 dimensions (`separation`, `layering`, `decoupling`, `state_boundaries`, `independence`, `maintainability`) for `gov-10` (`attempt=1`, `base_commit=be8eeed645998cf1867c4038e957972fd7533040`, `candidate_commit=2a0835c39ca1fc82de2434cc14e1f5371f5d4e5c`) and generate `statement.bin`:
```bash
python -m mac_companion.evaluator_attestation statement \
  --project-id m6-eda-agent \
  --task-id gov-10 \
  --attempt 1 \
  --candidate-commit 2a0835c39ca1fc82de2434cc14e1f5371f5d4e5c \
  --evaluator-id <evaluator_id> \
  --evaluator-workspace-id <ws_id> \
  --verdict <passed|changes_requested|rejected> \
  --evidence-file evidence.json \
  --rules-sha256 <sha256_of_AGENTS_md> > statement.bin
```
Deliver `verdict.md`, `evidence.json`, `statement.bin`, F005 JSON, and `SHA256SUMS` (with SHA-256 digests).
