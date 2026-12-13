# Factory Release Steward (`gov-9`)

## Trust Model
The Release Steward is a **deterministic, policy-gated** Ed25519 signing daemon running under the isolated `factory-evaluator` account (`UID 504`). It replaces 24/7 manual `sudo -H -u factory-evaluator sign.sh` runs without delegating signing authority to an LLM.

## Policy Checks (`C1`–`C7`)
1. `C1 STATEMENT_FORMAT`: Canonical UTF-8 JSON byte-exact match, exact 10-key schema `factory-evaluation-attestation-v1`, `verdict == "passed"`, allowlisted `rules_sha256`, valid `candidate_commit`/`task_id`/`attempt` (`int`, not `bool`, `1..20`).
2. `C2 EVIDENCE_HASH`: Canonical SHA-256 of `evidence.json` matches `statement.evidence_sha256`.
3. `C3 CI_RUNS`: Independent `builder_run_id` and `evaluator_run_id` (`push` events, distinct IDs, matching `validation/<slug>-builder` / `-evaluator` branches, `evaluator.created_at > builder.created_at`, `head_sha == candidate_commit`, all `required_jobs` `success`).
4. `C4 MAIN_ANCESTRY`: GitHub `/compare/main...{candidate}` status is `ahead` or `identical`.
5. `C5 EVALUATOR_ID`: Matches `evaluator_id_regex` and not in `evaluator_id_denylist`.
6. `C6 REPLAY`: Idempotent re-emit on identical `statement_sha256` for `{project}/{task}/{attempt}`, or reject `REPLAY_CONFLICT` on mismatch.
7. `C7 VETO_WINDOW`: Records `first_pass_at` on first full pass and signs only after `veto_window_seconds` (default `1800`s) elapses with all checks re-verified and no veto file present.

## Veto Usage
To pause all signing immediately:
```bash
touch /Users/Shared/factory-evaluator-tools/veto/ALL
```
To veto a specific request `<name>`:
```bash
touch "/Users/Shared/factory-evaluator-tools/veto/<name>"
```

## Honest Residual Risks (`R1`–`R3`)
- **R1 (Single Mac / Single GitHub Account)**: On one Mac with one Builder UID (`501`) and one GitHub account, automation cannot cryptographically prove evaluator independence; a compromised Builder could fabricate evaluator branches/verdicts. The steward enforces only what is verifiable on GitHub.
- **R2 (Admin Credential Scope)**: Until the Builder's `gh` credential is replaced with a fine-grained PAT lacking Administration/Secrets/Environments permissions, GitHub-side guards are policy rather than hard enforcement.
- **R3 (Veto Window)**: The `veto_window_seconds` delay is the remaining human-in-the-loop control before automatic signature issuance.

## Phase 2 Outline
Phase 2 adds a GitHub Actions `attestation-verify` required check and a GitHub App merge bot triggered via `pull_request_target` in a `main`-only protected environment.
