# Unattended Governed PR Verification & Auto-Merge (`gov-10`, Phase 2)

## Architecture
`gov-10` completes Phase 2 of the unattended release pipeline:
1. **Local Submission (`tools/release_steward/submit_request.py`)**:
   - `stage` atomically copies `statement.bin`, `evidence.json`, and `request.json` into the Release Steward inbox (`/Library/Application Support/FactoryReleaseSteward/inbox/<name>/`) using `O_NOFOLLOW | O_NONBLOCK` reads and `O_NOFOLLOW | O_EXCL` writes.
   - `format-pr-body` locally verifies the Release Steward's Ed25519 signature and emits a fenced `factory-release-attestation-v1` JSON block for the PR description.
2. **GitHub PR Verification (`tools/release_steward/verify_pr_attestation.py`, `attestation-verify` job)**:
   - Runs via `pull_request_target` on `main`, checking out **only** `github.event.pull_request.base.sha` (never untrusted PR head code) with `persist-credentials: false` and passing all PR metadata strictly through `env:` (zero `${{ ... }}` interpolation in `run:`).
   - Enforces `P1`–`P4`:
     - **`P1 PR_METADATA`**: `base == main`, same-repo PR (rejects forks), `validation/<slug>-builder` + `validation/<slug>-evaluator`, `candidate_commit == PR_HEAD_SHA`.
     - **`P2 STATEMENT_AND_SIGNATURE`**: Exact 10-key canonical statement, `verdict == "passed"`, `rules_sha256` matches `AGENTS.md` on `main`, valid Ed25519 signature against pinned public key `023d25f2db106a2413ea37e3e296d752c3c63574db960aed4cbea7cff6f264d2`.
     - **`P3 CI_RUNS`**: Distinct Builder & Evaluator `push` runs on `.github/workflows/test.yml` (`Offline tests`), `evaluator.created_at > builder.created_at`, all 5 required jobs `success`.
     - **`P4 TCB_AND_ANCESTRY` + TCB Freeze (`TCB_MODIFIED`)**: `status == "ahead"`, `behind_by == 0`, `0 < len(files) < 300`, workflow directory listing matches `main`, and **zero** changes/renames in `AGENTS.md`, `.github/**`, or `tools/release_steward/**`. Any PR touching the TCB is rejected by `attestation-verify` and requires manual Owner review/merge.
3. **GitHub App Auto-Merge (`tools/release_steward/github_app_merge.py`, `auto-merge` job)**:
   - Runs in protected environment `release-steward-merger` (`main` branch only), re-runs `verify_pr_attestation` as defense in depth, mints an RS256 GitHub App JWT + single-repo scoped installation token (`contents: write`, `pull_requests: write`), verifies live PR head state, and merges with atomic CAS `sha: pr_head_sha`.

## One-Time Owner Setup Checklist (After `gov-10` Acceptance & Merge)
1. Create a GitHub App (`m6-release-steward-merger`) with repository permissions: `Contents: Read & write`, `Pull requests: Read & write`, `Metadata: Read-only`. Install it on `jason-xhy/m6-eda-agent`.
2. Create GitHub Environment `release-steward-merger` restricted to deployment branch `main`:
   - Add environment variable `RELEASE_STEWARD_APP_ID`.
   - Add environment secret `RELEASE_STEWARD_APP_PRIVATE_KEY` (the App's PEM private key).
3. Update repository ruleset `main-protection` (`29103572`):
   - Add the GitHub App to **Bypass list** (`For pull requests only`).
   - Add `attestation-verify` to **Required status checks**.
   - Remove `Repository admin` from **Bypass list**.
4. Rotate local Builder `gh` credentials to a fine-grained PAT **without** `Administration`, `Secrets`, or `Environments` write permissions (closes residual risk `R2`).

## Residual Risk Continuity (`R1`–`R3`)
- `R1` (single Mac UID 501 / single GitHub account prior to PAT rotation) and `R3` (30-minute veto window) continue as documented in `docs/release-steward.md`. `R2` is closed once step 4 above is completed.
