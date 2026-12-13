# Factory Release Steward (`gov-9`)

## Trust Model & Filesystem Isolation
The Release Steward is a **deterministic, policy-gated** Ed25519 signing daemon running under the isolated `factory-evaluator` account (`UID 504`). It replaces 24/7 manual `sign.sh` runs without delegating signing authority to an LLM.

All runtime directories live under `/Library/Application Support/FactoryReleaseSteward` (`root:wheel`, `0755`), whose entire ancestor chain (`/`, `/Library`, `/Library/Application Support`) is `root`-owned and non-group/world-writable. The Builder (`UID 501`) cannot rename or replace `state/`, `outbox/`, `veto/`, or `inbox/`:
- `steward.py` (`root:wheel`, `0644`) & `config.json` (`root:wheel`, `0644`, public key derived directly by `root` from `/Users/factory-evaluator/keys/evaluator.pem`).
- `veto.sh` (`root:wheel`, `0755`): root-only helper to manage veto markers.
- `state/` (`factory-evaluator:wheel`, `0700`): holds `pending.json`, `signed.json`, `audit.jsonl`, and `launchd` stdout/stderr logs.
- `outbox/` (`factory-evaluator:wheel`, `0755`): `factory-evaluator` is the sole writer; `UID 501` can read results but cannot plant symlinks.
- `veto/` (`root:wheel`, `0755`): root-only writable; `UID 501` can inspect (`0755`) but cannot delete or rename veto markers.
- `inbox/` (`root:staff`, `1775`): sticky + `staff` group-writable so `UID 501` (`gid=20`) can submit request subdirectories without `sudo` while `factory-evaluator` (`gid=20`) reads them.

All steward file reads use `O_RDONLY | O_NONBLOCK | O_NOFOLLOW` + `fstat` regular-file verification, and all writes use `O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW` unique temp files with `os.fsync` and atomic `os.replace`.

## Policy Checks (`C1`–`C7`)
1. `C1 STATEMENT_FORMAT`: Canonical UTF-8 JSON byte-exact match, exact 10-key schema `factory-evaluation-attestation-v1`, `verdict == "passed"`, allowlisted `rules_sha256`, valid `candidate_commit`/`task_id`/`attempt` (`int`, not `bool`, `1..20`).
2. `C2 EVIDENCE_HASH`: Canonical SHA-256 of `evidence.json` matches `statement.evidence_sha256`.
3. `C3 CI_RUNS`: Independent `builder_run_id` and `evaluator_run_id` (`push` events, distinct IDs, matching `validation/<slug>-builder` / `-evaluator` branches, `evaluator.created_at > builder.created_at`, `head_sha == candidate_commit`, pinned `workflow_path` `.github/workflows/test.yml` & `workflow_name` `Offline tests`, all `required_jobs` `success`, AND workflow file blob SHA on `candidate_commit` matches `main` unless explicitly allowlisted).
4. `C4 MAIN_ANCESTRY`: GitHub `/compare/main...{candidate}` status is `ahead` or `identical`.
5. `C5 EVALUATOR_ID`: Matches `evaluator_id_regex` and not in `evaluator_id_denylist`.
6. `C6 REPLAY`: Idempotent re-emit on identical `statement_sha256` for `{project}/{task}/{attempt}`, or reject `REPLAY_CONFLICT` on mismatch.
7. `C7 VETO_WINDOW`: Records `first_pass_at` on first full pass and signs only after `veto_window_seconds` (default `1800`s) elapses with all checks re-verified and no veto marker matching any of `ALL`, `<request_name>`, `<task_id>`, `<task_id>--<attempt>`, `<candidate_commit>`, or `<statement_sha256>`.

## Veto Usage
To pause all signing immediately:
```bash
sudo "/Library/Application Support/FactoryReleaseSteward/veto.sh" ALL
```
To veto a specific task, attempt, candidate commit, or statement SHA-256:
```bash
sudo "/Library/Application Support/FactoryReleaseSteward/veto.sh" "<task_id>"
```
To list or clear veto markers:
```bash
"/Library/Application Support/FactoryReleaseSteward/veto.sh" --list
sudo "/Library/Application Support/FactoryReleaseSteward/veto.sh" --clear "<target>"
```

## Honest Residual Risks (`R1`–`R3`)
- **R1 (Single Mac / Single GitHub Account)**: While local `root`/`UID 504` filesystem boundaries now enforce `state/`, `outbox/`, `veto/`, and `C3` workflow pinning against `UID 501` tampering, on a single Mac with one Builder UID (`501`) and one GitHub account, automation still cannot cryptographically prove Evaluator independence; a compromised Builder could fabricate Evaluator branches/verdicts on GitHub.
- **R2 (Admin Credential Scope & Local `admin` Group)**: Until the Builder's `gh` credential is replaced with a fine-grained PAT lacking Administration/Secrets/Environments permissions, GitHub-side guards are policy rather than hard enforcement. Locally, `UID 501` is in macOS `admin` (`gid 80`) and can elevate via `sudo` only if the Operator authorizes it interactively.
- **R3 (Veto Window)**: With `root`-owned `0755` `veto/` and content-bound veto keys (`<task_id>`, `<task_id>--<attempt>`, `<candidate_commit>`, `<statement_sha256>`), `UID 501` cannot delete vetoes or bypass them by renaming inbox directories; the `veto_window_seconds` delay remains the human-in-the-loop brake before automatic signature issuance.

## Phase 2 Outline
Phase 2 adds a GitHub Actions `attestation-verify` required check and a GitHub App merge bot triggered via `pull_request_target` in a `main`-only protected environment.
