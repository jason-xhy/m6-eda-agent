# H001 — Real EDA Read-only Integration

Status: discovery in progress. This document records operator-supplied terminal evidence from 2026-12-09; it is not an independent reproduction.

## Repository boundary

- Product baseline: `main` at `b9977407015feaa32d698eac98c00970683dae65`.
- H001 branch: `eda/h001-readonly-integration`, created from the product baseline.
- F001 governance PR #1 remains Draft and must not be merged as part of H001.
- Use only a newly created public synthetic demo project. Never inspect or use private M6 Platform project data.
- Default to read-only. Do not invoke mutations, save, DRC, export, or project operations until the exact API and side effects are understood and the demo project is isolated.

## Verified local environment

Operator-reported on 2026-12-09:

- EasyEDA Pro CLI: `4.1.78.34f5b8d9`.
- `doctor`: endpoint connected, bridge version matches, result channel available.
- Existing editor sessions included a private project title. Do not call APIs against those sessions or close/abort them.
- CLI confirms `.eprj3` folder projects are bidirectionally synchronized with the editor. Disk edits reload automatically and editor saves land on disk automatically. Therefore never edit project files directly while the editor owns the project.

## Verified API discovery

The following names and signatures were returned by local `doc api`:

| API | Verified information | Caveat |
|---|---|---|
| `DMT_Project.getCurrentProjectInfo()` | no parameters; async; returns `IDMT_ProjectItem` or undefined | Reads whichever current document has last focus; avoid existing sessions |
| `SCH_PrimitiveComponent.getAllPinsByPrimitiveId(primitiveId)` | required string; async; returns `Array<ISCH_PrimitiveComponentPin>` | Beta |
| `SCH_PrimitiveComponent.getAll()` | listed in class index | Full method signature not yet queried |
| `SCH_PrimitiveComponent.getAllPrimitiveId()` | listed in class index | Full method signature not yet queried |
| `PCB_PrimitiveComponent.getAllPinsByPrimitiveId(primitiveId)` | listed in class index | Full method signature not yet queried; returns pads according to class description |
| `PCB_PrimitiveComponent.getAll()` | listed in class index | Full method signature not yet queried |
| `PCB_PrimitivePad.getAll()` | listed in class index | Full method signature not yet queried |
| `SCH_ManufactureData.getNetlistFile(fileName?, netlistType?)` | async; returns `File | undefined`; suggested local save via `SYS_FileSystem.saveFile` | Beta; save operation is a write and is not yet approved |
| `SCH_Netlist.getNetlist(type?)` | async; returns string | Deprecated; docs recommend `SCH_ManufactureData.getNetlistFile` |
| `PCB_Net.getAllNetsName()` | no parameters; async; returns `Array<string>` | Public; names alone do not prove connectivity |
| `SCH_Drc.check(strict,userInterface,includeVerboseError)` | three required arguments | Beta; not yet executed |
| `PCB_Drc.check(strict,userInterface,includeVerboseError)` | three required arguments | Beta; not yet executed |

The guessed classes `SCH_SourcePrimitiveComponent`, `SCH_SourcePin`, `PCB_SourcePrimitiveComponent`, and `SCH_SourceDocument` were rejected by this CLI build. Do not use these names.

## External API discovery

`doc external` requires a session identifier and supports progressive group/interface queries. First enumerate documentation only, using a dedicated public demo session once created. Do not run invoke calls against existing user sessions.

## Evidence still required

1. Create a separate public synthetic `.eprj3` project and record its path, creation method, and initial file inventory.
2. Open only that demo project in a dedicated session; record session ID and project path.
3. Query full signatures for component/pad enumeration and document/source APIs.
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
