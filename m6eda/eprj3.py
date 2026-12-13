"""Deterministic .eprj3 directory reader, manifest hasher, auditor, and consistency checker."""
from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

_UTF8_BOM = b"\xef\xbb\xbf"
_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")
_INVALID_VALUES = frozenset({"TBD", "?", "N/A", "NA", "UNKNOWN", "UNSET", "XXX"})


def _ensure_within_root(root: Path, candidate: Path) -> Path:
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f"path escapes project_dir: {candidate}")
    return resolved


def _read_clean_utf8(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith(_UTF8_BOM) or raw.startswith(_UTF16_BOMS):
        raise ValueError(f"BOM is not allowed in eprj3 file: {path.name}")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"invalid UTF-8 in {path.name}: {exc}") from exc


def project_manifest_sha256(project_dir: str | Path) -> str:
    """Compute a deterministic SHA-256 over all project files (sorted relative paths + bytes)."""
    root_input = Path(project_dir)
    if not root_input.exists() or not root_input.is_dir():
        raise ValueError(f"project_dir must be an existing directory: {project_dir}")
    root = root_input.resolve(strict=True)

    rel_files: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        for dname in sorted(dirnames):
            dpath = dp / dname
            if dpath.is_symlink():
                _ensure_within_root(root, dpath)
                raise ValueError(f"symlink directory not allowed in project_dir: {dpath}")
        dirnames.sort()
        for fname in sorted(filenames):
            fpath = dp / fname
            if fpath.is_symlink():
                _ensure_within_root(root, fpath)
                raise ValueError(f"symlink file not allowed in project_dir: {fpath}")
            resolved = _ensure_within_root(root, fpath)
            rel = resolved.relative_to(root).as_posix()
            if ".." in rel.split("/"):
                raise ValueError(f"invalid relative path: {rel}")
            rel_files.append((rel, resolved))

    rel_files.sort(key=lambda item: item[0])
    digest = hashlib.sha256()
    for rel, fpath in rel_files:
        rel_bytes = rel.encode("utf-8")
        data = fpath.read_bytes()
        digest.update(len(rel_bytes).to_bytes(4, "big"))
        digest.update(rel_bytes)
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def parse_record_stream(text: str, *, source_name: str = "<stream>") -> list[dict[str, Any]]:
    """Parse line-delimited `header||payload|\\n` records from .esch2/.epcb2 streams."""
    if not text:
        raise ValueError(f"empty record stream: {source_name}")
    records: list[dict[str, Any]] = []
    for lineno, raw_line in enumerate(text.splitlines(keepends=True), start=1):
        if raw_line.endswith("\r\n"):
            raise ValueError(f"{source_name}:{lineno}: CRLF line ending not allowed")
        line = raw_line[:-1] if raw_line.endswith("\n") else raw_line
        if not line:
            raise ValueError(f"{source_name}:{lineno}: empty record line")
        if "||" not in line or not line.endswith("|"):
            raise ValueError(f"{source_name}:{lineno}: malformed record delimiter")
        header_str, payload_with_bar = line.split("||", 1)
        payload_str = payload_with_bar[:-1]
        try:
            header = json.loads(header_str)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{source_name}:{lineno}: invalid header JSON: {exc}") from exc
        if not isinstance(header, dict) or not isinstance(header.get("type"), str):
            raise ValueError(f"{source_name}:{lineno}: header missing string 'type'")
        if payload_str == "":
            payload: Any = None
        else:
            try:
                payload = json.loads(payload_str)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{source_name}:{lineno}: invalid payload JSON: {exc}") from exc
        records.append({
            "line": lineno,
            "type": header["type"],
            "header": header,
            "payload": payload,
        })
    if not any(rec["type"] == "DOCHEAD" for rec in records):
        raise ValueError(f"{source_name}: missing DOCHEAD record")
    return records


def format_record(header: dict[str, Any], payload: Any) -> str:
    """Serialize a single `header||payload|` record without trailing newline."""
    h_str = json.dumps(header, separators=(",", ":"), ensure_ascii=False)
    p_str = "" if payload is None else json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    return f"{h_str}||{p_str}|"


def _split_documents(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    docs: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for rec in records:
        if rec["type"] == "DOCHEAD":
            payload = rec["payload"] if isinstance(rec["payload"], dict) else {}
            current = {
                "docType": payload.get("docType"),
                "uuid": payload.get("uuid"),
                "records": [rec],
            }
            docs.append(current)
        elif current is not None:
            current["records"].append(rec)
    return docs


def _parse_json_maybe(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return {}
    return {}


def _extract_schematic_components(docs: list[dict[str, Any]]) -> dict[str, Any]:
    footprint_titles: dict[str, str] = {}
    symbol_pins: dict[str, list[dict[str, str]]] = {}
    device_attrs: dict[str, dict[str, Any]] = {}

    for doc in docs:
        dtype = doc.get("docType")
        duuid = doc.get("uuid")
        recs = doc["records"]
        if dtype == "FOOTPRINT" and isinstance(duuid, str):
            for rec in recs:
                if rec["type"] == "META" and isinstance(rec["payload"], dict):
                    title = rec["payload"].get("title")
                    if isinstance(title, str) and title:
                        footprint_titles[duuid] = title
        elif dtype == "DEVICE" and isinstance(duuid, str):
            for rec in recs:
                if rec["type"] == "META" and isinstance(rec["payload"], dict):
                    attrs = rec["payload"].get("attributes")
                    if isinstance(attrs, dict):
                        device_attrs[duuid] = attrs
        elif dtype == "SYMBOL" and isinstance(duuid, str):
            pins_by_id: dict[str, dict[str, str]] = {}
            pin_order: list[str] = []
            for rec in recs:
                if rec["type"] == "PIN":
                    pid = rec["header"].get("id")
                    if isinstance(pid, str):
                        pins_by_id[pid] = {"id": pid, "number": "", "name": ""}
                        pin_order.append(pid)
                elif rec["type"] == "ATTR" and isinstance(rec["payload"], dict):
                    parent_id = rec["payload"].get("parentId")
                    if parent_id in pins_by_id:
                        key = rec["payload"].get("key")
                        val = rec["payload"].get("value")
                        val_str = "" if val is None else str(val)
                        if key == "Pin Number":
                            pins_by_id[parent_id]["number"] = val_str
                        elif key == "Pin Name":
                            pins_by_id[parent_id]["name"] = val_str
            symbol_pins[duuid] = [pins_by_id[pid] for pid in pin_order]

    components: list[dict[str, Any]] = []
    for doc in docs:
        if doc.get("docType") != "SCH_PAGE":
            continue
        recs = doc["records"]
        comp_recs: dict[str, dict[str, Any]] = {}
        comp_order: list[str] = []
        attrs_by_parent: dict[str, dict[str, Any]] = {}
        pin_nets: dict[tuple[str, str], str] = {}

        for rec in recs:
            rtype = rec["type"]
            hid = rec["header"].get("id")
            payload = rec["payload"] if isinstance(rec["payload"], dict) else {}
            if rtype == "COMPONENT" and isinstance(hid, str):
                comp_recs[hid] = rec
                comp_order.append(hid)
                attrs_by_parent.setdefault(hid, {})
            elif rtype == "ATTR":
                parent_id = payload.get("parentId")
                key = payload.get("key")
                if isinstance(parent_id, str) and isinstance(key, str):
                    attrs_by_parent.setdefault(parent_id, {})[key] = payload.get("value")
            elif rtype == "PIN_NET":
                comp_id = payload.get("componentId")
                pin_num = payload.get("pinNumber")
                net_name = payload.get("netName")
                if isinstance(comp_id, str) and pin_num is not None and isinstance(net_name, str):
                    pin_nets[(comp_id, str(pin_num))] = net_name

        for cid in comp_order:
            crec = comp_recs[cid]
            cpayload = crec["payload"] if isinstance(crec["payload"], dict) else {}
            cattrs = attrs_by_parent.get(cid, {})
            inline_attrs = cpayload.get("attrs") if isinstance(cpayload.get("attrs"), dict) else {}
            dev_info = _parse_json_maybe(inline_attrs.get("DeviceName"))
            dev_name = str(dev_info.get("name") or "")
            if "Designator" not in cattrs and dev_name.startswith("Drawing-Symbol"):
                continue

            ref_raw = cattrs.get("Designator")
            ref = "" if ref_raw is None else str(ref_raw).strip()

            fp_raw = cattrs.get("Footprint")
            fp_uuid = "" if fp_raw is None else str(fp_raw).strip()
            fp_info = _parse_json_maybe(inline_attrs.get("FootprintName"))
            dev_uuid = str(cattrs.get("Device") or dev_info.get("uuid") or "").strip()
            dev_meta = device_attrs.get(dev_uuid, {})
            dev_fp_info = _parse_json_maybe(dev_meta.get("FootprintName"))

            fp_name = (
                footprint_titles.get(fp_uuid)
                or (str(fp_info.get("name")) if fp_info.get("name") else "")
                or fp_uuid
                or (str(dev_fp_info.get("name")) if dev_fp_info.get("name") else "")
            )

            val_raw = cattrs.get("Value")
            if val_raw is None or str(val_raw).strip() == "":
                val_raw = cattrs.get("Name")
            value = "" if val_raw is None else str(val_raw).strip()

            sym_uuid = str(cattrs.get("Symbol") or dev_meta.get("Symbol") or "").strip()
            pins: list[dict[str, Any]] = []
            for p in symbol_pins.get(sym_uuid, []):
                pnum = p["number"]
                net = pin_nets.get((cid, pnum), "unobserved")
                pins.append({"number": pnum, "name": p["name"], "net": net})

            components.append({
                "id": cid,
                "ref": ref,
                "footprint": fp_name,
                "footprint_uuid": fp_uuid,
                "value": value,
                "device_uuid": dev_uuid,
                "symbol_uuid": sym_uuid,
                "pins": pins,
            })

    return {
        "components": components,
        "footprint_titles": footprint_titles,
    }


def _extract_pcb_components(
    docs: list[dict[str, Any]],
    external_fp_titles: dict[str, str] | None = None,
) -> dict[str, Any]:
    footprint_titles: dict[str, str] = dict(external_fp_titles or {})
    footprint_pads: dict[str, list[str]] = {}
    device_attrs: dict[str, dict[str, Any]] = {}

    for doc in docs:
        dtype = doc.get("docType")
        duuid = doc.get("uuid")
        recs = doc["records"]
        if dtype == "FOOTPRINT" and isinstance(duuid, str):
            pads: list[str] = []
            for rec in recs:
                if rec["type"] == "META" and isinstance(rec["payload"], dict):
                    title = rec["payload"].get("title")
                    if isinstance(title, str) and title:
                        footprint_titles[duuid] = title
                elif rec["type"] == "PAD" and isinstance(rec["payload"], dict):
                    pnum = rec["payload"].get("num")
                    if pnum is not None:
                        pads.append(str(pnum))
            footprint_pads[duuid] = pads
        elif dtype == "DEVICE" and isinstance(duuid, str):
            for rec in recs:
                if rec["type"] == "META" and isinstance(rec["payload"], dict):
                    attrs = rec["payload"].get("attributes")
                    if isinstance(attrs, dict):
                        device_attrs[duuid] = attrs

    components: list[dict[str, Any]] = []
    nets: list[str] = []
    for doc in docs:
        if doc.get("docType") != "PCB":
            continue
        recs = doc["records"]
        comp_recs: dict[str, dict[str, Any]] = {}
        comp_order: list[str] = []
        attrs_by_parent: dict[str, dict[str, Any]] = {}
        pad_nets_by_comp: dict[str, dict[str, str]] = {}

        for rec in recs:
            rtype = rec["type"]
            hid = rec["header"].get("id")
            payload = rec["payload"] if isinstance(rec["payload"], dict) else {}
            if rtype == "NET" and isinstance(hid, str):
                try:
                    parsed_id = json.loads(hid)
                    if isinstance(parsed_id, list) and len(parsed_id) >= 2 and parsed_id[1]:
                        nets.append(str(parsed_id[1]))
                except json.JSONDecodeError:
                    pass
            elif rtype == "PAD_NET" and isinstance(hid, str):
                try:
                    parsed_id = json.loads(hid)
                    if isinstance(parsed_id, list) and len(parsed_id) >= 3:
                        cid = str(parsed_id[1])
                        pad_num = str(parsed_id[2])
                        pad_net = str(payload.get("padNet") or "")
                        pad_nets_by_comp.setdefault(cid, {})[pad_num] = pad_net
                except json.JSONDecodeError:
                    pass
            elif rtype == "COMPONENT" and isinstance(hid, str):
                comp_recs[hid] = rec
                comp_order.append(hid)
                attrs_by_parent.setdefault(hid, {})
            elif rtype == "ATTR":
                parent_id = payload.get("parentId")
                key = payload.get("key")
                if isinstance(parent_id, str) and isinstance(key, str):
                    attrs_by_parent.setdefault(parent_id, {})[key] = payload.get("value")

        for cid in comp_order:
            crec = comp_recs[cid]
            cpayload = crec["payload"] if isinstance(crec["payload"], dict) else {}
            cattrs = attrs_by_parent.get(cid, {})
            inline_attrs = cpayload.get("attrs") if isinstance(cpayload.get("attrs"), dict) else {}
            dev_info = _parse_json_maybe(inline_attrs.get("DeviceName"))

            ref_raw = cattrs.get("Designator")
            ref = "" if ref_raw is None else str(ref_raw).strip()

            fp_raw = cattrs.get("Footprint")
            fp_uuid = "" if fp_raw is None else str(fp_raw).strip()
            dev_uuid = str(cattrs.get("Device") or dev_info.get("uuid") or "").strip()
            dev_meta = device_attrs.get(dev_uuid, {})
            dev_fp_info = _parse_json_maybe(dev_meta.get("FootprintName"))

            fp_name = (
                footprint_titles.get(fp_uuid)
                or fp_uuid
                or (str(dev_fp_info.get("name")) if dev_fp_info.get("name") else "")
            )

            val_raw = cattrs.get("Value")
            if val_raw is None or str(val_raw).strip() == "":
                val_raw = cattrs.get("Name")
            value = "" if val_raw is None else str(val_raw).strip()

            comp_pad_nets = pad_nets_by_comp.get(cid, {})
            pad_nums = list(dict.fromkeys([*footprint_pads.get(fp_uuid, []), *comp_pad_nets.keys()]))
            pads = [{"number": pnum, "net": comp_pad_nets.get(pnum, "")} for pnum in pad_nums]

            components.append({
                "id": cid,
                "ref": ref,
                "footprint": fp_name,
                "footprint_uuid": fp_uuid,
                "value": value,
                "device_uuid": dev_uuid,
                "pads": pads,
            })

    return {
        "components": components,
        "nets": sorted(set(nets)),
    }


def load_eprj3_project(project_dir: str | Path) -> dict[str, Any]:
    """Load and validate an .eprj3 folder project."""
    root_input = Path(project_dir)
    if not root_input.exists() or not root_input.is_dir():
        raise ValueError(f"project_dir must be an existing directory: {project_dir}")
    root = root_input.resolve(strict=True)
    manifest_sha256 = project_manifest_sha256(root)

    eprj3_files = sorted(root.glob("*.eprj3"))
    if len(eprj3_files) != 1:
        raise ValueError(f"expected exactly one .eprj3 manifest in {project_dir}, found {len(eprj3_files)}")
    manifest_path = _ensure_within_root(root, eprj3_files[0])
    try:
        manifest = json.loads(_read_clean_utf8(manifest_path))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid .eprj3 JSON manifest: {exc}") from exc
    if not isinstance(manifest, dict) or not isinstance(manifest.get("profile"), dict):
        raise ValueError("invalid .eprj3 manifest: missing 'profile' object")

    profile = manifest["profile"]
    schematics_map = profile.get("schematics")
    sheets_map = profile.get("sheets")
    pcbs_map = profile.get("pcbs")
    if not isinstance(schematics_map, dict) or not schematics_map:
        raise ValueError("missing schematic definitions in .eprj3 profile")
    if not isinstance(sheets_map, dict) or not sheets_map:
        raise ValueError("missing sheet definitions in .eprj3 profile")
    if not isinstance(pcbs_map, dict) or not pcbs_map:
        raise ValueError("missing PCB definitions in .eprj3 profile")

    sch_files: list[Path] = []
    for sheet_info in sheets_map.values():
        if not isinstance(sheet_info, dict):
            raise ValueError("invalid sheet entry in .eprj3 profile")
        sch_uuid = sheet_info.get("schematic_uuid")
        sheet_title = sheet_info.get("title")
        sch_info = schematics_map.get(sch_uuid) if isinstance(sch_uuid, str) else None
        if not isinstance(sch_info, dict) or not isinstance(sheet_title, str) or not sheet_title:
            raise ValueError("invalid schematic/sheet mapping in .eprj3 profile")
        sch_name = sch_info.get("name")
        if not isinstance(sch_name, str) or not sch_name:
            raise ValueError("invalid schematic name in .eprj3 profile")
        candidate = _ensure_within_root(root, root / "sch" / sch_name / f"{sheet_title}.esch2")
        if not candidate.is_file():
            raise ValueError(f"missing schematic file: {candidate.relative_to(root).as_posix()}")
        sch_files.append(candidate)

    pcb_files: list[Path] = []
    for pcb_info in pcbs_map.values():
        if not isinstance(pcb_info, dict) or not isinstance(pcb_info.get("title"), str) or not pcb_info["title"]:
            raise ValueError("invalid PCB entry in .eprj3 profile")
        candidate = _ensure_within_root(root, root / "pcb" / f"{pcb_info['title']}.epcb2")
        if not candidate.is_file():
            raise ValueError(f"missing PCB file: {candidate.relative_to(root).as_posix()}")
        pcb_files.append(candidate)

    sch_docs: list[dict[str, Any]] = []
    for spath in sch_files:
        recs = parse_record_stream(_read_clean_utf8(spath), source_name=spath.relative_to(root).as_posix())
        sch_docs.extend(_split_documents(recs))

    pcb_docs: list[dict[str, Any]] = []
    for ppath in pcb_files:
        recs = parse_record_stream(_read_clean_utf8(ppath), source_name=ppath.relative_to(root).as_posix())
        pcb_docs.extend(_split_documents(recs))

    sch_data = _extract_schematic_components(sch_docs)
    pcb_data = _extract_pcb_components(pcb_docs, external_fp_titles=sch_data["footprint_titles"])

    return {
        "schema": "m6-eprj3-project-v1",
        "project_name": manifest.get("name", ""),
        "manifest_path": manifest_path.relative_to(root).as_posix(),
        "manifest_sha256": manifest_sha256,
        "schematic_files": [p.relative_to(root).as_posix() for p in sch_files],
        "pcb_files": [p.relative_to(root).as_posix() for p in pcb_files],
        "schematic": sch_data["components"],
        "pcb": pcb_data["components"],
        "pcb_nets": pcb_data["nets"],
    }


def audit_eprj3(project_dir: str | Path) -> dict[str, Any]:
    """Audit an .eprj3 project for component, value, footprint, and presence defects."""
    project = load_eprj3_project(project_dir)
    findings: list[dict[str, Any]] = []

    for side in ("schematic", "pcb"):
        rows = project[side]
        counts = Counter(row["ref"] for row in rows if row["ref"])
        for ref, count in sorted(counts.items()):
            if count > 1:
                findings.append({"rule": "duplicate_ref", "side": side, "ref": ref})
        for row in rows:
            for field in ("ref", "footprint"):
                if not row[field].strip():
                    findings.append({"rule": "missing_field", "side": side, "ref": row["ref"], "field": field})
            val = row["value"].strip()
            if not val:
                findings.append({"rule": "missing_value", "side": side, "ref": row["ref"]})
            elif val.upper() in _INVALID_VALUES:
                findings.append({"rule": "invalid_value_format", "side": side, "ref": row["ref"], "value": val})

    sch_by_ref = {r["ref"]: r for r in project["schematic"] if r["ref"]}
    pcb_by_ref = {r["ref"]: r for r in project["pcb"] if r["ref"]}
    for ref in sorted(set(sch_by_ref) - set(pcb_by_ref)):
        findings.append({"rule": "missing_on_pcb", "ref": ref})
    for ref in sorted(set(pcb_by_ref) - set(sch_by_ref)):
        findings.append({"rule": "missing_on_schematic", "ref": ref})
    for ref in sorted(set(sch_by_ref) & set(pcb_by_ref)):
        sfp = sch_by_ref[ref]["footprint"]
        pfp = pcb_by_ref[ref]["footprint"]
        if sfp and pfp and sfp != pfp:
            findings.append({
                "rule": "footprint_mismatch_sch_pcb",
                "ref": ref,
                "schematic_footprint": sfp,
                "pcb_footprint": pfp,
            })

    return {
        "schema": "m6-eprj3-audit-v1",
        "project_name": project["project_name"],
        "manifest_sha256": project["manifest_sha256"],
        "schematic_count": len(project["schematic"]),
        "pcb_count": len(project["pcb"]),
        "findings": findings,
    }


def check_eprj3_consistency(project_dir: str | Path) -> dict[str, Any]:
    """Compare schematic vs PCB components, footprints, and pin-to-pad nets."""
    project = load_eprj3_project(project_dir)
    sch_by_ref = {r["ref"]: r for r in project["schematic"] if r["ref"]}
    pcb_by_ref = {r["ref"]: r for r in project["pcb"] if r["ref"]}

    missing_on_pcb = sorted(set(sch_by_ref) - set(pcb_by_ref))
    missing_on_schematic = sorted(set(pcb_by_ref) - set(sch_by_ref))
    footprint_mismatch: list[dict[str, str]] = []
    pin_pad_net_mismatch: list[dict[str, str]] = []
    unobserved_schematic_pins: list[dict[str, str]] = []

    for ref in sorted(set(sch_by_ref) & set(pcb_by_ref)):
        scomp = sch_by_ref[ref]
        pcomp = pcb_by_ref[ref]
        if scomp["footprint"] != pcomp["footprint"]:
            footprint_mismatch.append({
                "ref": ref,
                "schematic_footprint": scomp["footprint"],
                "pcb_footprint": pcomp["footprint"],
            })
        pcb_pads = {p["number"]: p["net"] for p in pcomp["pads"]}
        for pin in scomp["pins"]:
            pnum = pin["number"]
            snet = pin["net"]
            if snet == "unobserved":
                unobserved_schematic_pins.append({
                    "ref": ref,
                    "pin": pnum,
                    "pcb_net": pcb_pads.get(pnum, ""),
                })
                continue
            pnet = pcb_pads.get(pnum)
            if pnet is None or pnet != snet:
                pin_pad_net_mismatch.append({
                    "ref": ref,
                    "pin": pnum,
                    "schematic_net": snet,
                    "pcb_net": "" if pnet is None else pnet,
                })

    has_errors = bool(
        missing_on_pcb or missing_on_schematic or footprint_mismatch or pin_pad_net_mismatch
    )
    return {
        "schema": "m6-eprj3-consistency-v1",
        "project_name": project["project_name"],
        "manifest_sha256": project["manifest_sha256"],
        "status": "inconsistent" if has_errors else "consistent",
        "missing_on_pcb": missing_on_pcb,
        "missing_on_schematic": missing_on_schematic,
        "footprint_mismatch": footprint_mismatch,
        "pin_pad_net_mismatch": pin_pad_net_mismatch,
        "unobserved_schematic_pins": unobserved_schematic_pins,
    }
