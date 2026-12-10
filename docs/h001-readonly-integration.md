# H001 — Real EDA Read-only Integration

Status: API signature discovery completed for the listed methods; isolated public demo project and real data extraction remain pending. This document records operator-supplied terminal evidence; it is not an independent reproduction.

## Repository boundary

- Product baseline: `main` at `b9977407015feaa32d698eac98c00970683dae65`.
- H001 branch: `eda/h001-readonly-integration`, created from the product baseline.
- F001 governance PR #1 remains Draft and must not be merged as part of H001.
- Use only a newly created public synthetic demo project. Never inspect or use private M6 Platform project data.
- Default to read-only. Do not invoke mutations, save, DRC, export, or project operations until the exact API and side effects are understood and the demo project is isolated.

## Verified local environment

Operator-reported on 2026-12-09:

- Previous EasyEDA Pro CLI: `4.1.78.34f5b8d9` (superseded after user-upgraded client).
- Current EasyEDA Pro CLI: `4.1.128.eafc08c8`.
- After launching the installed app from `/Applications`, `doctor` returned endpoint `JLCEDAPro3cd6246e`, `connected=true`, `bridgeVersion=4.1.128.eafc08c8`, `versionMatch=true`, `resultChannel=true`, `durationMs=8`.
- Earlier doctor calls in SSH and before the installed GUI app was launched returned timeout or `connected=false`; do not assume the earlier root cause is fully established.
- Existing editor sessions included a private project title. Do not call APIs against those sessions or close/abort them.
- CLI confirms `.eprj3` folder projects are bidirectionally synchronized with the editor. Disk edits reload automatically and editor saves land on disk automatically. Therefore never edit project files directly while the editor owns the project.

## Verified API discovery

The following names and signatures were returned by local `doc api`:

| API | Verified signature / return | Caveat |
|---|---|---|
| `SCH_PrimitiveComponent.getAll(componentType?, allSchematicPages?)` | Optional `ESCH_PrimitiveComponentType`, optional boolean; returns `Array<ISCH_PrimitiveComponent>` | Beta. `allSchematicPages=true` includes only already loaded pages; it does not load unopened pages. |
| `SCH_PrimitiveComponent.getAllPrimitiveId(componentType?, allSchematicPages?)` | Same optional filters; returns `Array<string>` | Beta; same loaded-page limitation. |
| `SCH_PrimitiveComponent.getAllPinsByPrimitiveId(primitiveId)` | Required string; returns `Array<ISCH_PrimitiveComponentPin>` | Beta; docs say missing component can return `undefined`, so treat as optional. |
| `PCB_PrimitiveComponent.getAll(layer?, primitiveLock?)` | Optional component layer and lock filter; returns `Array<IPCB_PrimitiveComponent>` | Beta. |
| `PCB_PrimitiveComponent.getAllPinsByPrimitiveId(primitiveId)` | Required string; returns `Array<IPCB_PrimitiveComponentPad>` | Beta; returns Pad objects only, not embedded footprint primitives such as FILL. |
| `PCB_PrimitivePad.getAll(layer?, net?, primitiveLock?, padType?)` | Optional layer, net name, lock filter and pad type; returns `Array<IPCB_PrimitivePad>` | Beta; excludes embedded footprint primitives (example: some USB-C FILL objects). |
| `PCB_Net.getAllNetsName()` | No parameters; returns `Array<string>` | Public; network names alone do not prove component-pad connectivity. |
| `DMT_Project.getCurrentProjectInfo()` | No parameters; async; returns `IDMT_ProjectItem` or undefined | Reads the project associated with the currently focused schematic/PCB/panel. Must only be called after the isolated demo is explicitly active. |
| `DMT_Project.createProject(projectFriendlyName, projectName?, teamUuid?, folderUuid?, description?, collaborationMode?, fileFormat?)` | Beta; returns project UUID or undefined. `fileFormat` accepts `eprj2` / `eprj3`. | Mutating operation. Creates a project but does not initialize schematic/PCB/board/home documents. `fileFormat` only applies in semi-offline/full-offline mode; verify actual generated extension. Not yet called. |
| `SCH_ManufactureData.getNetlistFile(fileName?, netlistType?)` | Async; returns `File | undefined`; docs suggest local save via `SYS_FileSystem.saveFile` | Beta; export/save is a write and requires a separate explicit approval. |
| `SCH_Netlist.getNetlist(type?)` | Async; returns string | Deprecated; docs recommend `SCH_ManufactureData.getNetlistFile`. |
| `SCH_Drc.check(strict,userInterface,includeVerboseError)` | Three required arguments | Beta; not executed. |
| `PCB_Drc.check(strict,userInterface,includeVerboseError)` | Three required arguments | Beta; not executed. |

The guessed classes `SCH_SourcePrimitiveComponent`, `SCH_SourcePin`, `PCB_SourcePrimitiveComponent`, and `SCH_SourceDocument` were rejected by this CLI build. Do not use these names.

## External API discovery

`doc external` requires a session identifier and supports progressive group/interface queries. First enumerate documentation only, using a dedicated public demo session once created. Do not run invoke calls against existing user sessions.

## Evidence still required

1. Confirm how the installed client is running (online/offline) and whether `DMT_Project.createProject` can create a local `.eprj3` in that mode. Create a separate disposable public synthetic project only after confirming destination and ownership; record its path, creation method, and initial file inventory.
2. Open only that demo project in a dedicated session; record session ID and project path.
3. Query getter/interface schemas for `ISCH_PrimitiveComponent`, `ISCH_PrimitiveComponentPin`, `IPCB_PrimitiveComponent`, `IPCB_PrimitiveComponentPad`, `IPCB_PrimitivePad`, and `IDMT_ProjectItem`; determine stable state getters for designator, UUID, pin number, pad number, parent component, and net mapping.
4. Determine whether API calls are pure reads and whether they require active document focus.
5. Extract raw component, pin/pad, net and project metadata without modifying the project.
6. For file export, explicitly approve and document the local output path before calling `SYS_FileSystem.saveFile`.
7. Hash original project files and exported evidence with SHA-256. Preserve raw output and command exit codes.
8. Implement a versioned converter only after actual payload shapes are captured.
9. Validate reference designators, library/device identifiers, symbol pins, PCB pads, pad-to-net mapping, net partitions, and schematic/PCB correspondence. Do not infer missing mappings.
10. Keep DRC separate until beta API behavior and side effects are verified on the disposable demo project.

## Safety and acceptance rules

- No API calls against private or pre-existing user sessions.
- No direct disk edits to an open `.eprj3` project.
- No create/modify/delete/save/DRC/order actions until explicitly authorized for the isolated demo project.
- A successful CLI bridge health check is not evidence of successful project extraction.
- Synthetic unit tests are not real EDA acceptance.
- Record each stage with CLI version, exact command/API, session/project identity, raw output, exit status, hashes, and converter version.
- Evaluator must use a separate fresh read-only checkout and must not modify source.
- No merge or release is authorized by this task.


## Updated API discovery evidence — EasyEDA Pro 4.1.128.eafc08c8

Operator supplied the complete output of `doc api` queries for the methods above. The CLI command completed and returned the full signatures. All calls were documentation queries only; no EDA API method was invoked and no project was created or read.

Important extraction constraints from the new signatures:

- Schematic enumeration defaults to the current loaded page. Passing `allSchematicPages=true` does not auto-open pages; the API only returns components from pages already loaded.
- Schematic component type filters include part, sheet, netflag, netport, non-electrical symbol, short-circuit flag, off-page connector, differential-pair flag, and CBB symbol. For component-only extraction use the documented `COMPONENT` enum value rather than silently mixing markers and drawings.
- PCB component enumeration supports layer and primitive-lock filters.
- PCB component pin enumeration actually returns `IPCB_PrimitiveComponentPad` objects, not a generic pin interface; embedded footprint graphics are excluded.
- PCB global pad enumeration also excludes embedded footprint primitives. Therefore it cannot be treated as a complete footprint-geometry inventory.
- `PCB_Net.getAllNetsName()` returns names only. Connectivity validation needs pad-level net assignment and schematic pin/net relationships; a matching net-name list alone is insufficient.
- `DMT_Project.getCurrentProjectInfo()` is focus-sensitive. It must not be run until the isolated demo is confirmed as the active document.
- `DMT_Project.createProject` is Beta and mutating. It creates an empty project tree without initializing schematic/PCB/board/home documents. Its `fileFormat` argument is only effective in semi-offline or full-offline mode. No project creation was performed by the documentation query.
- The currently verified Bridge version is `4.1.128.eafc08c8`; API payload schemas and getter methods still need to be queried against that version before converter implementation.

Next operator probe should inspect only CLI help/session metadata and interface docs; do not invoke `createProject`, `getCurrentProjectInfo`, `getAll`, or any project-scoped API until a dedicated demo session has been created and selected. Do not reveal private project titles or paths in shared logs.


## Automated CLI discovery extension — 2026-12-09/10

The official EasyEDA Pro CLI guide confirms that `invoke` runs JavaScript in a selected editor session and defaults `--ext-uuid` to the built-in `eda` extension. It accepts `--code-file -` for stdin, and warns that `ok:true` means the script ran, not that the operation succeeded. Therefore the first read-only integration does **not** require building/importing a custom `.eext` package; a custom extension may be useful later for persistent UI integration, but must not block safe use of the built-in API.

Official source: https://prodocs.easyeda.com/cn/api/guide/cli.html

A still needs a verified dedicated demo session before any project-scoped `invoke`. Never call `invoke` against an existing or unknown user session. Do not expose a generic remote JavaScript execution tool to ChatGPT or the cloud inbox.

New allowlisted read-only CLI operations:
- `eda.invoke_help`: fixed argv `LCEDA-Pro invoke --help`.
- `eda.functions_help`: fixed argv `LCEDA-Pro functions --help`.

These are exposed through Companion MCP and Daemon A's private inbox poller. The poller uses the existing authenticated GitHub CLI session and can run in the foreground; it has not been started or installed as a background service. The cloud result includes only bounded, redacted CLI help output. No JavaScript is executed, no session is enumerated, and no project is accessed by these two operations.

Next: obtain the actual `invoke --help` and `functions --help` output from the Mac using the new cloud tasks. Then implement a local, fixed-template invocation bridge. It must accept a locally pinned dedicated demo session ID, never a task-supplied session ID or arbitrary JS source. First invocation should be a runtime-only self-test (editor version/client mode), before enabling any project data reads.


## Automated Mac evidence — 2026-12-10

The temporary same-user Aqua pilot running commit 07affc94 successfully returned the 11 prior documentation/help/Doctor receipts. Doctor task A-DOCTOR-AQUA-003 (source 9e18857abd6ab284a823676dfe17722d605a515a) returned exit code 0, bridge_connected=true, version_match=true and result_channel=true, elapsed 1098 ms. The user also reported granting Python 3.15 a file-access prompt; the causal relationship is unproven. A recent private status mirror observed A polling and B unobserved. This establishes the real read-only CLI roundtrip, not persistent installation, independent evaluation or project extraction.

Six further immutable read-only documentation requests under control commit 35aad47e25f17b2453272c55d52f1053600e4212 all returned CLI exit code 0 and JSON ok:true:

| Method | Return / invocation | Caveat |
|---|---|---|
| ISCH_PrimitiveComponent.getAllPins() | async Array<ISCH_PrimitiveComponentPin> | Beta. |
| IPCB_PrimitiveComponent.getAllPins() | async Array<IPCB_PrimitiveComponentPad> | Beta. |
| ISCH_PrimitiveComponent.getState_Footprint() | synchronous ISCH_LibraryObjectInfo; libraryUuid and uuid required in the object, name optional | Example notes unbound footprint may be undefined. |
| IPCB_PrimitiveComponent.getState_Footprint() | synchronous IPCB_PrimitiveComponentLibraryItemInfo or undefined; libraryUuid and uuid required in the object, name optional | Reports editor-memory binding, not proof of persistence to disk. |
| IPCB_PrimitivePad.getState_Net() | synchronous string or undefined | Missing net is not a named net. |
| IPCB_PrimitivePad.getState_PadNumber() | synchronous string | Preserve string identifiers, including leading zeros. |

Provenance (SHA-256 of the CLI stdout, in the same order; task IDs refer to the private control ledger, not public project data):

| Task ID | stdout SHA-256 |
|---|---|
| A-DOC-SCH-PINS-002 | 43811a78af02bf85fb13ba780f37e981f41dd9d794ecb4bb1d42fdd383ee845a |
| A-DOC-PCB-PINS-002 | 172044886eb5a0fbf6fb6820a77d907d8ddfd3842b3fdebd8aad57f41d77d25a |
| A-DOC-SCH-FOOTPRINT-002 | 321c940237e0ae4b33a538506a766162613862305363d856af9214bf867da335 |
| A-DOC-PCB-FOOTPRINT-002 | 527c6925cc3a450500481e5ce634e927cb24ba668c8160a3f6d043c6fdd36009 |
| A-DOC-PCB-PAD-NET-002 | 31d91d1ec985f76d468cc3281acfa6b1cbfa573769a3ce55584048cfdbd7a123 |
| A-DOC-PCB-PAD-NUMBER-002 | 7149a92703029689b9b7f84d5c8b71543b491fe3f242be3d7dae7bb1b5a718e8 |

These were documentation lookups, not invocations of the methods. The vendor examples contain create/delete calls and were NOT executed. The adapter must preserve library identity separately from optional display names; distinguish unsaved editor-memory evidence from disk evidence; preserve unknown or missing net/footprint fields; and not assume inherited component-pad getter behavior until verified. No project or existing editor session was accessed. The next project-scoped probe still requires a separately pinned, authorized public synthetic demo session. Do not restart the functioning pilot merely to apply the queued delivery-source fix.
