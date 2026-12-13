# Independent Evaluator Handoff — `gov-9` Release Steward (Attempt 2)

**Date**: 2026-12-13  
**Repository**: `https://github.com/jason-xhy/m6-eda-agent`  
**Task ID**: `gov-9` (Attempt 2)  
**Base Commit (`main`)**: `3a28d89831a870553f92ab29c0ed4ffdcc67d50d`  
**Attempt-1 Baseline**: `validation/gov-9-1016c27-builder` @ `1016c2761ca5dd3ba2016a0230279a3acfe8b6a1` (`changes_requested`, Evaluator CI `49056929937`, findings `F1`–`F9`)  
**Attempt-2 Candidate Branch**: `validation/gov-9-2961f1c-builder`  
**Attempt-2 Candidate Commit**: `2961f1c857352a89409169a7944d093e16f7f38f`  
**Builder CI Run**: `49058845907` (`Offline tests`, 5/5 `completed/success`: `updater-contract`, `mcp-contract`, `whitebox-coverage`, `blackbox-contract`, `test`; `test_real_openssl_sign_and_self_verify ... ok` ran on Ubuntu CI)

---

## 1. Attempt-1 Findings Disposition (`F1`–`F9`, `R1`–`R3`)

| ID | Severity | Attempt-1 Finding | Attempt-2 Fix (`2961f1c857352a89409169a7944d093e16f7f38f`) | Status |
| :--- | :--- | :--- | :--- | :--- |
| `F1` | Critical | Shared parent dir owned by UID 501 allowed `state/` & `veto/` rename/replacement (`X1`, `X2`, `X3`) | Moved all runtime paths into `/Library/Application Support/FactoryReleaseSteward` (`root:wheel`, `0755`), whose ancestors (`/`, `/Library`, `/Library/Application Support`) are `root`-owned; `state/` (`factory-evaluator:wheel 0700`), `outbox/` (`factory-evaluator:wheel 0755`), `veto/` (`root:wheel 0755`), `inbox/` (`root:staff 1775`); `install.sh` derives `PUBKEY_HEX` directly as `root` from the `factory-evaluator` PEM key | Fixed |
| `F2` | High | `install.sh` used `install -d` as root on untrusted paths (`X7`) | Added `assert_safe_dir` / `assert_safe_file` / `assert_not_symlink` across parent chain & targets; removed `install -d`; uses `mkdir` + `chown -h` + `chmod` and `mktemp` + `mv -f`; `uninstall.sh` checks `[[ ! -L ]]` | Fixed |
| `F3` | High | Outbox/state writes & inbox reads lacked `O_NOFOLLOW` / `O_NONBLOCK` (`X4`) | `steward.py` uses `_assert_real_dir` (`os.lstat`), `_read_regular_file` (`O_RDONLY \| O_NONBLOCK \| O_NOFOLLOW` + `fstat`), `_write_bytes_atomic_nofollow` (`O_WRONLY \| O_CREAT \| O_EXCL \| O_NOFOLLOW` + `fsync` + `os.replace`), and `O_NOFOLLOW \| O_APPEND` for `audit.jsonl` | Fixed |
| `F4` | High | `C3` checked job names only without pinning workflow or `main` blob parity (`X6`) | `C3` pins `workflow_path` (`.github/workflows/test.yml`) and `workflow_name` (`Offline tests`) on both runs, and verifies candidate workflow file blob SHA matches `main` (unless explicitly allowlisted) | Fixed |
| `F5` | Medium | Per-request veto keyed only by mutable directory name (`X5`) | `_check_veto` checks `ALL`, `<request_name>`, `<task_id>`, `<task_id>--<attempt>`, `<candidate_commit>`, and `<statement_sha256>` | Fixed |
| `F6` | Medium | `1777` `veto/` allowed UID 501 to delete UID 501 veto files | `veto/` is `root:wheel` `0755` managed via `veto.sh` (root-only write) | Fixed |
| `F7` | Low | `steward-inbox` `0755` gave UID 501 no non-root write channel | `inbox/` is `root:staff` `1775` (sticky + `staff` group-writable) | Fixed |
| `F8` | Low | `test_real_openssl_sign_and_self_verify` skipped on Ubuntu CI | Added `find_ed25519_openssl()` so real OpenSSL test executes on both macOS and Ubuntu CI (`test_real_openssl_sign_and_self_verify ... ok` confirmed in Run `49058845907`) | Fixed |
| `F9` | Info | `launchd` log paths sat under replaceable parent dir | Moved `StandardOutPath`/`StandardErrorPath` into `APP_DIR/state/` | Fixed |
| `R1`–`R3` | Docs | `R1` omitted local FS boundaries; `R2` omitted macOS `admin` `gid 80`; `R3` overstated veto window | Updated `docs/release-steward.md` `R1`–`R3` with accurate local FS enforcement boundaries, `gid 80` `sudo` note, and root-owned `veto/` guarantees | Fixed |

---

## 2. Independent Verification Protocol (Attempt 2)

**Constraint**: The evaluator **must NOT** run `install.sh`, `uninstall.sh`, or `veto.sh` with `sudo`.

### 2.1 Fresh Checkout & Core Invariants
```bash
git fetch origin validation/gov-9-2961f1c-builder
git checkout -B eval-gov9-attempt2 2961f1c857352a89409169a7944d093e16f7f38f
git rev-parse HEAD
# Expected: 2961f1c857352a89409169a7944d093e16f7f38f
git diff --stat 3a28d89831a870553f92ab29c0ed4ffdcc67d50d..HEAD -- \
  factory_core/__init__.py \
  factory_core/evaluation.py \
  factory_core/result.py \
  factory_core/task.py \
  factory_core/workflow.py
# Expected: empty output (0 diff)
```

### 2.2 Python 3.9, Bash Syntax & Static Script Review
- Run `/usr/bin/python3 -m py_compile tools/release_steward/steward.py`, `/usr/bin/python3 tools/release_steward/steward.py --help`, and `/usr/bin/python3 -m unittest tests.test_release_steward -v`.
- Run `bash -n tools/release_steward/install.sh tools/release_steward/uninstall.sh tools/release_steward/veto.sh`.
- Statically inspect `install.sh`, `uninstall.sh`, and `veto.sh` (permissions, symlink guards, atomic `mktemp` writes, parent-chain UID/mode checks).

### 2.3 Adversarial Re-Verification (`X1`–`X7` + FIFO Probe)
- Re-run `X1`–`X7` probes against `steward.py` and `install.sh` logic, plus FIFO (`os.mkfifo`) non-blocking rejection in `inbox/<req>/statement.bin`.
- Verify `X4` (outbox/state symlink refusal), `X5` (content-bound veto across directory renames), `X6` (workflow path/name & `main` blob parity rejection), and `C1`–`C7` gates.

### 2.4 Formal F004 Suites & Second Independent CI
Unset proxy variables (`unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY ALL_PROXY all_proxy`) and run with fresh unique `GITHUB_RUN_ID`s:
- `GITHUB_JOB=blackbox-contract GITHUB_RUN_ID=<unique_bb_id> python -m scripts.run_iteration_suite blackbox --output blackbox.json` (plus non-symlink `TMPDIR` run)
- `GITHUB_JOB=whitebox-coverage GITHUB_RUN_ID=<unique_wb_id> python -m scripts.run_iteration_suite whitebox --output whitebox.json --coverage-output coverage.json`
- `python -m unittest discover -s tests`

Push to trigger the second independent CI run:
```bash
git push origin HEAD:refs/heads/validation/gov-9-2961f1c-evaluator
```

### 2.5 F005 Architecture Review & `statement.bin` (`attempt=2`)
Fill out all 6 F005 dimensions for `gov-9` (`attempt=2`, `base_commit=3a28d89831a870553f92ab29c0ed4ffdcc67d50d`, `candidate_commit=2961f1c857352a89409169a7944d093e16f7f38f`) and generate `statement.bin`:
```bash
python -m mac_companion.evaluator_attestation statement \
  --project-id m6-eda-agent \
  --task-id gov-9 \
  --attempt 2 \
  --candidate-commit 2961f1c857352a89409169a7944d093e16f7f38f \
  --evaluator-id <evaluator_id> \
  --evaluator-workspace-id <ws_id> \
  --verdict <passed|changes_requested|rejected> \
  --evidence-file evidence.json \
  --rules-sha256 <sha256_of_AGENTS_md> > statement.bin
```
Deliver `verdict.md`, `evidence.json`, `statement.bin`, F005 JSON, and `SHA256SUMS` (with SHA-256 digests).
