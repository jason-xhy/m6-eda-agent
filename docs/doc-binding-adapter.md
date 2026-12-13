# Documentation Binding Adapter (`factory_adapter`)

`factory_adapter` provides domain-neutral project documentation discovery and isolated workspace execution outside `factory_core`, enforcing a strict four-way separation of concerns and fail-closed security boundaries.

## Four-Way Separation

1. **Capability (`ApprovedTool` catalog)**:
   Defined in trusted host code. Command tools specify an immutable `fixed_argv` tuple and exact normalized `doc_commands` strings. File tools (`read_file`, `write_file`) are explicitly typed as `read_only` or `workspace_write` and cannot define `fixed_argv` or `doc_commands`.
2. **Data (project documentation)**:
   Passive, bounded UTF-8 reads (`_MAX_DOC_BYTES = 64 KiB`) of `markdown`, `makefile`, or `pyproject` files strictly inside the project root. Extracted command candidates are normalized and matched by exact equality against `ApprovedTool.doc_commands`.
3. **Policy (`factory-adapter-policy-v1`)**:
   Declarative allowlist (`allowed_tools`), bounded step budget (`1 <= max_steps <= 20`), `allow_workspace_write` gate, and `require_source_invariance` gate. `workspace_write` tools cannot appear in `allowed_tools` unless `allow_workspace_write=True`.
4. **Configuration (`factory-adapter-config-v1`)**:
   Runtime selection of `doc_path`, `doc_format`, `selected_tools`, and `max_steps`. Configuration can only narrow the policy allowlist and step budget; any attempt to expand permissions fails closed.

## Fail-Closed Threat Model

- **No shell execution**: All command tools run via `subprocess.run(..., shell=False)` with pre-approved `fixed_argv` and zero dynamic arguments. Shell metacharacters (`|`, `;`, `&`, `$`, `` ` ``, `>`, `<`, `\r`, `\n`) in documentation are rejected.
- **No unapproved commands**: Any documented command absent from the approved catalog or omitted from `selected_tools` raises `DocBindingError`.
- **Path & symlink containment**: `safe_project_path` rejects `..`, `.`, absolute paths, backslashes, NUL bytes, trailing slashes, and any symlinked root, directory, or file. File reads use `O_RDONLY | O_NOFOLLOW | O_NONBLOCK` with `S_ISREG` verification.
- **Atomic, symlink-safe writes**: `_atomic_write_utf8` rejects symlinked targets (`os.path.islink(target)`), creates temp files with `O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW` at mode `0600`, fsyncs, and atomically replaces the target. Overwriting the bound documentation file is rejected.
- **Isolated workspace & source invariance**: `prepare_isolated_workspace` copies the source tree into a fresh mode-`0700` directory under a non-symlink `workspace_parent`. When `require_source_invariance=True`, `execute_bound_project_task` verifies the source SHA-256 manifest is unchanged after workflow completion before binding the result via `factory_core.result.verify_result_body`.
- **Dependency isolation**: `factory_adapter` depends only on the Python standard library and `factory_core`.
