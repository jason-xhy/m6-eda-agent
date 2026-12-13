"""Safe wrapper for LCEDA-Pro CLI format validation and headless read-only inspection."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from m6eda.eprj3 import load_eprj3_project

_DEFAULT_LCEDA_BIN = "/Applications/嘉立创EDA(专业版).app/Contents/MacOS/LCEDA-Pro"
_ALLOWED_MODES = frozenset({"OFFLINE", "HALF_OFFLINE"})

_INSPECT_JS_TEMPLATE = """
const sheetUuids = __SHEET_UUIDS__;
const pcbUuids = __PCB_UUIDS__;
const offline = await eda.sys_Environment.isOfflineMode();
const halfOffline = await eda.sys_Environment.isHalfOfflineMode();
const version = await eda.sys_Environment.getEditorCurrentVersion();
const val = async (obj, method) =>
  typeof obj[method] === "function" ? (await obj[method]()) ?? null : null;

const openAndWait = async (uuid) => {
  for (let i = 0; i < 15; i++) {
    const tab = await eda.dmt_EditorControl.openDocument(uuid);
    if (tab) {
      await eda.dmt_EditorControl.waitForDocumentReady(uuid);
      return tab;
    }
    await new Promise(r => setTimeout(r, 300));
  }
  throw new Error("document did not open: " + uuid);
};

const schematic = [];
for (const uuid of sheetUuids) {
  await openAndWait(uuid);
  const parts = (await eda.sch_PrimitiveComponent.getAll()) || [];
  for (const part of parts) {
    const ref = await val(part, "getState_Designator");
    if (!ref) continue;
    const pins = [];
    for (const pin of (await part.getAllPins()) || []) {
      pins.push({number: await val(pin, "getState_PinNumber"), name: await val(pin, "getState_PinName")});
    }
    schematic.push({
      ref,
      footprint: await val(part, "getState_Footprint"),
      value: await val(part, "getState_Value"),
      pins,
    });
  }
}

const pcb = [];
let nets = [];
for (const uuid of pcbUuids) {
  await openAndWait(uuid);
  const parts = (await eda.pcb_PrimitiveComponent.getAll()) || [];
  for (const part of parts) {
    const pads = [];
    for (const pad of (await part.getAllPins()) || []) {
      pads.push({number: await val(pad, "getState_PadNumber"), net: await val(pad, "getState_Net")});
    }
    pcb.push({
      ref: await val(part, "getState_Designator"),
      footprint: await val(part, "getState_Footprint"),
      value: await val(part, "getState_Value"),
      pads,
    });
  }
  nets = (await eda.pcb_Net.getAllNetsName()) || [];
}

return {
  offline,
  halfOffline,
  version,
  schCount: schematic.length,
  pcbCount: pcb.length,
  schematic,
  pcb,
  nets: Array.isArray(nets) ? nets : []
};
""".strip()


def _build_inspect_js(project_dir: Path, manifest_path: str) -> str:
    manifest_data = json.loads((project_dir / manifest_path).read_text(encoding="utf-8"))
    profile = manifest_data.get("profile") if isinstance(manifest_data, dict) else {}
    sheets = profile.get("sheets") if isinstance(profile, dict) else {}
    pcbs = profile.get("pcbs") if isinstance(profile, dict) else {}
    sheet_uuids = list(sheets.keys()) if isinstance(sheets, dict) else []
    pcb_uuids = list(pcbs.keys()) if isinstance(pcbs, dict) else []
    return (
        _INSPECT_JS_TEMPLATE
        .replace("__SHEET_UUIDS__", json.dumps(sheet_uuids))
        .replace("__PCB_UUIDS__", json.dumps(pcb_uuids))
    )


def default_lceda_binary() -> str:
    """Return the default LCEDA-Pro CLI binary path."""
    return os.environ.get("LCEDA_PRO_BIN", _DEFAULT_LCEDA_BIN)


def _run_lceda(binary: str, args: list[str], *, timeout: int = 30) -> dict[str, Any]:
    env = dict(os.environ)
    for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "all_proxy"):
        env.pop(k, None)
    proc = subprocess.run(
        [binary, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )
    stdout = proc.stdout.strip()
    if not stdout:
        raise RuntimeError(f"LCEDA-Pro {' '.join(args)} returned empty output (rc={proc.returncode}): {proc.stderr.strip()}")
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"LCEDA-Pro {' '.join(args)} returned non-JSON output: {stdout[:200]}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"LCEDA-Pro {' '.join(args)} returned unexpected JSON type")
    if proc.returncode != 0 and data.get("ok") is not False:
        raise RuntimeError(f"LCEDA-Pro {' '.join(args)} failed with rc={proc.returncode}")
    return data


def _extract_payload(resp: dict[str, Any]) -> dict[str, Any]:
    for key in ("value", "data"):
        sub = resp.get(key)
        if isinstance(sub, dict):
            return sub
    return resp


def query_mode(binary: str | None = None) -> str:
    """Query the current LCEDA-Pro run mode and enforce OFFLINE or HALF_OFFLINE."""
    bin_path = binary or default_lceda_binary()
    resp = _run_lceda(bin_path, ["mode", "query"])
    payload = _extract_payload(resp)
    raw_mode = payload.get("mode") if isinstance(payload.get("mode"), str) else resp.get("mode")
    if not isinstance(raw_mode, str):
        raise ValueError(f"unable to determine LCEDA-Pro mode from response: {resp}")
    normalized = raw_mode.strip().upper().replace("-", "_")
    if normalized not in _ALLOWED_MODES:
        raise ValueError(f"unsafe LCEDA-Pro mode {normalized!r}; expected OFFLINE or HALF_OFFLINE")
    return normalized


def validate_eprj3_format(project_dir: str | Path, *, binary: str | None = None) -> dict[str, Any]:
    """Run `LCEDA-Pro format validate` on all .esch2 and .epcb2 files in project_dir."""
    bin_path = binary or default_lceda_binary()
    root = Path(project_dir).resolve(strict=True)
    project = load_eprj3_project(root)
    rel_files = [*project["schematic_files"], *project["pcb_files"]]

    results: list[dict[str, Any]] = []
    all_ok = True
    for rel in rel_files:
        fpath = root / rel
        resp = _run_lceda(bin_path, ["format", "validate", "--file", str(fpath)])
        payload = _extract_payload(resp)
        summary = payload.get("summary")
        error_count = int(summary.get("error", 0)) if isinstance(summary, dict) else 1
        ok = bool(payload.get("ok", resp.get("ok", error_count == 0))) and error_count == 0
        if not ok:
            all_ok = False
        results.append({
            "file": rel,
            "ok": ok,
            "error": error_count,
            "warning": int(summary.get("warning", 0)) if isinstance(summary, dict) else 0,
            "raw": resp,
        })

    return {
        "schema": "m6-lceda-format-validate-v1",
        "project_name": project["project_name"],
        "manifest_sha256": project["manifest_sha256"],
        "ok": all_ok,
        "files": results,
    }


def inspect_eprj3_headless(project_dir: str | Path, *, binary: str | None = None) -> dict[str, Any]:
    """Stage a disposable copy, open headless, run read-only eda.* inspection, and close."""
    bin_path = binary or default_lceda_binary()
    mode = query_mode(bin_path)
    root = Path(project_dir).resolve(strict=True)
    project = load_eprj3_project(root)

    with tempfile.TemporaryDirectory() as tmpdir:
        copy_dir = Path(tmpdir).resolve() / root.name
        shutil.copytree(root, copy_dir)
        copy_eprj3 = copy_dir / project["manifest_path"]

        open_resp = _run_lceda(bin_path, ["open", "--path", str(copy_eprj3), "--headless"])
        data = _extract_payload(open_resp)
        session_id = data.get("sessionId")
        headless = data.get("headless")
        if not session_id or headless is not True:
            if session_id:
                try:
                    _run_lceda(bin_path, ["session", "close", "--session", str(session_id), "--destroy"])
                except Exception:
                    pass
            raise RuntimeError(f"headless open did not return headless=True and sessionId: {open_resp}")

        try:
            inspect_js = _build_inspect_js(root, project["manifest_path"])
            invoke_resp = _run_lceda(
                bin_path,
                ["invoke", "--session", str(session_id), "--code", inspect_js],
            )
            return {
                "schema": "m6-lceda-inspect-v1",
                "mode": mode,
                "session_id": str(session_id),
                "headless": True,
                "project_name": project["project_name"],
                "manifest_sha256": project["manifest_sha256"],
                "inspection": _extract_payload(invoke_resp),
            }
        finally:
            try:
                _run_lceda(bin_path, ["session", "close", "--session", str(session_id), "--destroy", "true"])
            except Exception:
                pass
            try:
                _run_lceda(bin_path, ["session", "abort", "--session", str(session_id)])
            except Exception:
                pass
