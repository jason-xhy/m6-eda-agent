# Mac Companion D001/D002 prototype handoff

## Current status

- D001 security design committed in `docs/mac-companion-daemon-design.md`.
- D002 one-shot manifest runner committed on `eda/h001-readonly-integration`.
- Latest prototype commit: `6125948722126815725478828a0ea6b861d6729a`.
- This is a source prototype only. It has not been installed, run, or tested on the user's Mac.
- No LaunchAgent, background polling, GitHub transport, or automatic push has been implemented.

## Files

- `mac_companion/protocol.py`: strict JSON schema and allowlisted operation validation.
- `mac_companion/runner.py`: fixed argument-vector mapping for `eda.version`, `eda.doctor`, and `eda.doc_api`; uses `shell=False`.
- `mac_companion/__main__.py`: one-shot local entry point.
- `tests/test_mac_companion.py`: protocol and mocked-runner tests.

## Important prototype limitations

- Runner currently accepts an explicit local CLI path as a Python argument; production must load it only from trusted local configuration, never from a task manifest.
- Output is bounded but not yet fully redacted. Do not upload output to cloud until a tested sanitizer is added.
- Local ledger is a simple JSON list, not crash-safe under concurrent workers. Only one worker may run; production should use SQLite transaction/unique task ID.
- Task manifest authenticity is not yet verified. A SHA-1 commit-shaped field is metadata, not a signature. Production transport must verify the task commit is reachable from a pinned trusted branch and ideally signed/approved.
- Expiry validation and task IDs reduce stale/replay risk but do not establish author identity.
- No network polling or GitHub writeback exists.
- No EDA invoke, external API execution, project open, export, save, DRC, or project file access is allowed in this prototype.
- Error paths and subprocess timeout behavior require additional tests and hardening.

## Local verification instructions

On Mac, after switching to this branch and confirming a clean worktree:

```bash
python3 -m unittest tests.test_mac_companion -v
python3 -m unittest discover -s tests -v
```

Then create a harmless manifest for `eda.version` or `eda.doctor` in a temporary local directory and run:

```bash
python3 -m mac_companion --inbox /tmp/m6-task.json --outbox /tmp/m6-result.json --ledger /tmp/m6-processed.json
```

Do not use a GitHub-sourced task yet. Inspect result JSON locally; do not upload raw output before sanitizer review.

## Next engineering gates

1. Run tests locally and record exact output/exit code.
2. Add result redaction and robust SQLite replay ledger.
3. Add signature/branch ancestry verification before accepting cloud tasks.
4. Add a local approval mechanism for new operation IDs.
5. Implement GitHub inbox read-only polling.
6. Implement result upload only after sanitizer and credential-scope review.
7. Independent security evaluation in separate read-only worktree.
8. Only then request explicit user approval to install LaunchAgent.
