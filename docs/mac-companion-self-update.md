# D003 — Companion Self-Update and Recovery Protocol

Status: signed manifest verification and safe artifact staging are implemented as inactive library code. No production key is pinned, no release has been activated, no worker has been restarted, and no LaunchAgent is installed.

## 1. Desired behavior

When ChatGPT determines from execution evidence that a failure is caused by the Companion itself (rather than EDA, network, permissions, user data, or an invalid task), it may prepare a new Companion release. The Mac side can discover, verify, stage, and install that release, then restart and report its new version.

This is controlled self-maintenance, not unrestricted self-modifying code.

## 2. Mandatory trust boundary

The running worker must NOT directly overwrite its own executable/source while processing a cloud task. The update path is a separate, small, locally installed updater/supervisor with a narrower responsibility.

Roles:

- **ChatGPT planner:** diagnoses evidence, proposes a release, prepares release notes and expected tests. It cannot sign a release using the Mac's private key.
- **GitHub release/inbox:** stores immutable versioned artifact, manifest, signature and changelog.
- **Local updater:** verifies provenance and integrity, stages candidate, runs offline tests, swaps versions atomically, and rolls back if health checks fail.
- **Companion worker:** executes allowlisted tasks; it cannot change updater trust roots, signature policy, or its own updater.

## 3. Signed update manifest

The update manifest is canonical JSON with exact fields:

```json
{
  "schema_version": "1",
  "release_id": "companion-0.2.0",
  "target": "macos-arm64",
  "artifact": "companion-0.2.0.tar.gz",
  "artifact_sha256": "<64 lowercase hex>",
  "signature": "companion-0.2.0.sig",
  "min_updater_version": "0.1.0",
  "from_versions": ["0.1.0"],
  "healthcheck": "companion.selftest",
  "created_at": "<UTC ISO-8601>",
  "expires_at": "<UTC ISO-8601>"
}
```

The signature covers the exact canonical manifest bytes plus artifact digest, and is verified against a public key pinned locally during initial installation. The private signing key is never stored on the Mac daemon, in GitHub repository secrets exposed to CI, or in a task manifest. Key rotation requires a separately approved updater trust-root transition.

A SHA-256 digest alone is not authenticity. A Git commit SHA alone is not a release signature. Unsigned, expired, wrong-platform, unknown-key, downgrade, replayed, or unapproved releases are rejected.

## 4. Update state machine

```text
IDLE
  -> OFFER_RECEIVED
  -> MANIFEST_VALIDATED
  -> SIGNATURE_VERIFIED
  -> ARTIFACT_DOWNLOADED
  -> HASH_VERIFIED
  -> STAGED
  -> LOCAL_TESTS_PASSED
  -> AWAITING_LOCAL_APPROVAL
  -> BACKUP_CREATED
  -> INSTALLING
  -> RESTARTING
  -> HEALTHCHECK_PASSED
  -> COMMITTED

Any failure after BACKUP_CREATED:
  -> ROLLBACK
  -> RESTART_OLD_VERSION
  -> REPORT_FAILURE
```

The default policy is **stage then request local approval**. Automatic installation may be enabled only later by explicit user policy, and only for a signed release from an already trusted key, compatible version, passing tests, and no privilege increase. The user can always disable updates.

## 5. Atomic install and rollback

- Install each version into a separate immutable version directory.
- Never patch the currently running source tree in place.
- Verify artifact path traversal, symlinks, file types, file count, expanded size, and allowed file list before extraction.
- Stage on the same filesystem as the install root.
- Run tests in a sandboxed, unprivileged subprocess with no EDA project mounts and no secrets.
- Preserve previous known-good version and its manifest/signature.
- Switch a small active-version pointer atomically (rename/replace), not by partially copying files over a live installation.
- Restart via a fixed supervisor entry point, not task-supplied commands.
- Require post-restart self-test and a short stability window before deleting old versions.
- On crash, failed healthcheck, or timeout, supervisor restores the previous pointer and restarts the previous version.
- Keep at least two known-good versions and a bounded rollback history.

### Controller-owned local test installation

For a cold two-phase update, the trusted local controller calls
`stage_update` with an operation UUID and the signed bundle. This records
the installation identity, prior and target releases, signed material
digests, and the expanded tree. The local approval boundary calls
`approve_staged_update` for that UUID with a timezone-aware expiration.
The approval binds the exact persisted stage record. The installation root
and its records must be writable only by the trusted local controller.

A later process calls `resume_staged_update` with the same UUID and bundle,
the locally pinned key, and fixed restart and health callbacks. It checks the
approval and the current installation, reverifies the signed bundle, and
compares the expanded tree before recording a start and switching the
active pointer. A durable start consumes approval for activation. A retry
of a recorded terminal operation returns its audit record. After an
interruption with a pending start, `recover_update` records the observed
pointer and service state without replaying the restart.

The trusted single-call `run_update` is still available for its existing
callers. These controller functions are for a local test installation. The
ordinary worker task interface has no approval or activation operation.

## 6. Update task schema and permissions

The normal task runner's operations remain limited to read-only EDA/metadata actions. Update offers are a separate message type handled only by the updater.

A task can request:
- `update.check`: fetch metadata only.
- `update.stage`: download and verify a release, but do not activate it.
- `update.activate`: accepted only after local approval token/state created by a local user interaction; never from a plain ChatGPT manifest alone.
- `update.rollback`: local supervisor recovery action; cloud can request diagnosis but cannot force arbitrary paths or versions.

The worker cannot invoke `update.activate` directly. It can only notify the supervisor of a verified staged release.

## 7. Failure attribution and diagnosis

ChatGPT should classify a failed task before proposing a daemon update:

- `companion_defect`: protocol/parser/ledger/runner defect, reproducible with a minimal fixture.
- `environment_failure`: missing CLI, permissions, disk full, OS incompatibility.
- `eda_failure`: EDA Bridge/API/project error.
- `task_failure`: invalid, expired, unsupported, or unauthorized task.
- `transport_failure`: GitHub/network/auth/rate-limit issue.
- `unknown`: insufficient evidence.

Only `companion_defect` may generate an update proposal. All other categories should generate diagnostics or a blocked result, not a code update.

Each update proposal must cite the failing task ID, exact worker version, relevant sanitized output hashes, reproduction test, root cause, changed files, test results, security impact, and rollback plan.

## 8. Audit and anti-loop controls

- Every release has a unique ID and monotonically increasing version.
- The updater stores installed version, manifest digest, signer key ID, install time and prior version locally.
- A release ID can be attempted only once unless a local user resets the failed-attempt record.
- Failed releases are quarantined; do not repeatedly retry them.
- Limit update checks and downloads; reject oversized artifacts.
- Do not update while EDA sessions are performing writes; current release policy remains read-only.
- Never automatically update the EDA application, user projects, Python runtime, shell profile, LaunchAgents, SSH keys, Git credentials, or system configuration.
- Update logs are sanitized before cloud upload.
- Independent evaluator reviews every updater change; no self-approval.

## 9. Rollout

1. Implement manifest schema validation and release-state database tests.
2. Implement signature verification against a pinned public key.
3. Implement safe archive inspection and staging into a versioned directory.
4. Implement local approval UI/CLI and atomic activation helper.
5. Implement supervisor restart and rollback tests using a dummy worker, not EDA.
6. Run independent security review and fault-injection tests.
7. Only then request explicit approval to install/enable a LaunchAgent.
8. First production update is manual, staged, locally approved, and rollback-tested.

## 10. Acceptance tests

- Tampered manifest/artifact/signature rejected.
- Wrong platform, unknown signer, expired release, downgrade, replay rejected.
- Archive traversal, symlink escape, oversized archive, unexpected file rejected.
- Existing worker remains intact if staging or tests fail.
- Power loss/crash at each transition recovers to old or new complete version, never a partial tree.
- Failed healthcheck triggers rollback.
- Cloud task alone cannot activate a release or alter trusted public keys.
- Update cannot target arbitrary filesystem paths or change unrelated Mac configuration.


## Implementation evidence — staging only

Implemented:
- `mac_companion/update_manifest.py`: strict schema, duplicate-key rejection, canonical JSON, semantic-version monotonicity, minimum updater version, platform and expiry validation, Ed25519 signature verification.
- `mac_companion/updater.py`: artifact digest validation; bounded archive inspection; rejects path traversal, symlinks, hardlinks, devices, FIFOs, duplicate paths and unexpected top-level paths; extracts only regular files/directories with restrictive permissions; atomically stages into a versioned directory.
- `requirements-updater.txt`: optional `cryptography` dependency.
- `tests/test_mac_companion_updater.py`: uses ephemeral test keys only; no production key or private signing material is stored in the repository.

The staging API returns `activated: false`. It does not change an active pointer, overwrite the running worker, restart a process, alter LaunchAgents, or access EDA projects. The production public key must be pinned by a separately trusted bootstrap step. Builder/ChatGPT cannot choose or replace this key.

Still missing:
1. An immutable production release publisher and a trusted signer outside the Mac worker/Builder.
2. A local-only approval token bound to release ID, manifest digest, current version, expiry and user identity.
3. A separate bootstrap updater/supervisor not replaceable by the worker.
4. Atomic active-version pointer switch and restart through a fixed supervisor entry point.
5. Post-restart health check, stability window and automatic rollback to the previous known-good version.
6. Fault-injection and independent security review.

Until all six are complete and tested, A cannot claim autonomous self-update. The foreground Daemon A can poll and execute fixed read-only CLI tasks, but it is not installed as a background service and cannot upgrade itself.


## CI evidence — 2026-12-09/10

At commit `c5c9b9213c5c0b564fb27eb47914467968bb6b0c`:
- Main test job: 166 collected, 154 passed, 12 optional dependency tests skipped.
- MCP contract: 14 passed.
- Updater contract: 17 passed.
- All jobs succeeded.

The updater tests generate ephemeral Ed25519 keys inside CI and discard them. No production signing key or trust root was generated, pinned, or stored.
