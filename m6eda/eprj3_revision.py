"""Controlled, approval-gated revision planning and atomic rollback for .eprj3 projects."""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable

from factory_core.typed_plan import validate_typed_plan
from m6eda.eprj3 import (
    _read_clean_utf8,
    format_record,
    load_eprj3_project,
    parse_record_stream,
    project_manifest_sha256,
)

_PLAN_SCHEMA = "m6-eprj3-revision-plan-v1"
_SUPPORTED_OPS = frozenset({"set_component_footprint", "set_component_value", "set_pcb_pad_net"})
_TYPED_CAPABILITY_SPECS = {
    "eprj3_set_component_footprint": {
        "params": {"side": "string", "ref": "string", "footprint": "string"},
        "output_type": "string",
        "side_effect": "bounded_write",
        "risk_tier": "medium",
    },
    "eprj3_set_component_value": {
        "params": {"side": "string", "ref": "string", "value": "string"},
        "output_type": "string",
        "side_effect": "bounded_write",
        "risk_tier": "medium",
    },
    "eprj3_set_pcb_pad_net": {
        "params": {"ref": "string", "pad": "string", "net": "string"},
        "output_type": "string",
        "side_effect": "bounded_write",
        "risk_tier": "medium",
    },
}


def _canonical_sha256(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _validate_and_enrich_operations(project: dict[str, Any], operations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(operations, list) or not operations:
        raise ValueError("operations must be a non-empty list")

    sch_by_ref: dict[str, list[dict[str, Any]]] = {}
    for comp in project["schematic"]:
        sch_by_ref.setdefault(comp["ref"], []).append(comp)
    pcb_by_ref: dict[str, list[dict[str, Any]]] = {}
    for comp in project["pcb"]:
        pcb_by_ref.setdefault(comp["ref"], []).append(comp)

    seen_targets: set[tuple[str, ...]] = set()
    enriched: list[dict[str, Any]] = []

    for idx, op in enumerate(operations):
        if not isinstance(op, dict):
            raise ValueError(f"operation[{idx}] must be an object")
        op_type = op.get("op")
        if op_type not in _SUPPORTED_OPS:
            raise ValueError(f"unsupported operation: {op_type!r}")

        if op_type in ("set_component_footprint", "set_component_value"):
            side = op.get("side")
            ref = op.get("ref")
            if side not in ("schematic", "pcb"):
                raise ValueError(f"operation[{idx}]: side must be 'schematic' or 'pcb'")
            if not isinstance(ref, str) or not ref.strip():
                raise ValueError(f"operation[{idx}]: ref must be a non-empty string")
            by_ref = sch_by_ref if side == "schematic" else pcb_by_ref
            matches = by_ref.get(ref, [])
            if len(matches) != 1:
                raise ValueError(f"operation[{idx}]: target {side}:{ref!r} must exist uniquely (found {len(matches)})")
            target_key = (op_type, side, ref)
            if target_key in seen_targets:
                raise ValueError(f"duplicate target in operations: {target_key}")
            seen_targets.add(target_key)

            if op_type == "set_component_footprint":
                new_fp = op.get("footprint")
                if not isinstance(new_fp, str) or not new_fp.strip():
                    raise ValueError(f"operation[{idx}]: footprint must be a non-empty string")
                enriched.append({
                    "op": op_type,
                    "side": side,
                    "ref": ref,
                    "before": matches[0]["footprint"],
                    "after": new_fp,
                })
            else:
                new_val = op.get("value")
                if not isinstance(new_val, str) or not new_val.strip():
                    raise ValueError(f"operation[{idx}]: value must be a non-empty string")
                enriched.append({
                    "op": op_type,
                    "side": side,
                    "ref": ref,
                    "before": matches[0]["value"],
                    "after": new_val,
                })

        elif op_type == "set_pcb_pad_net":
            ref = op.get("ref")
            pad = op.get("pad")
            net = op.get("net")
            if not isinstance(ref, str) or not ref.strip():
                raise ValueError(f"operation[{idx}]: ref must be a non-empty string")
            if not isinstance(pad, str) or not pad.strip():
                raise ValueError(f"operation[{idx}]: pad must be a non-empty string")
            if not isinstance(net, str):
                raise ValueError(f"operation[{idx}]: net must be a string")
            matches = pcb_by_ref.get(ref, [])
            if len(matches) != 1:
                raise ValueError(f"operation[{idx}]: PCB target {ref!r} must exist uniquely")
            pad_matches = [p for p in matches[0]["pads"] if p["number"] == pad]
            if len(pad_matches) != 1:
                raise ValueError(f"operation[{idx}]: pad {ref}.{pad} must exist uniquely")
            target_key = (op_type, "pcb", ref, pad)
            if target_key in seen_targets:
                raise ValueError(f"duplicate target in operations: {target_key}")
            seen_targets.add(target_key)
            enriched.append({
                "op": op_type,
                "side": "pcb",
                "ref": ref,
                "pad": pad,
                "before": pad_matches[0]["net"],
                "after": net,
            })

    return enriched


def _build_and_validate_typed_plan(operations: list[dict[str, Any]]) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []
    for idx, op in enumerate(operations, start=1):
        op_type = op["op"]
        if op_type == "set_component_footprint":
            cap = "eprj3_set_component_footprint"
            inputs = {"side": op["side"], "ref": op["ref"], "footprint": op["after"]}
        elif op_type == "set_component_value":
            cap = "eprj3_set_component_value"
            inputs = {"side": op["side"], "ref": op["ref"], "value": op["after"]}
        else:
            cap = "eprj3_set_pcb_pad_net"
            inputs = {"ref": op["ref"], "pad": op["pad"], "net": op["after"]}
        steps.append({
            "step_id": f"step_{idx}",
            "capability": cap,
            "inputs": inputs,
            "output_type": "string",
            "after": [] if idx == 1 else [f"step_{idx - 1}"],
        })

    typed_plan = {
        "schema_version": "1",
        "task_id": "eprj3-revision",
        "attempt": 1,
        "mode": "bounded_write",
        "max_risk_tier": "medium",
        "max_tool_calls": len(steps),
        "fail_closed": True,
        "steps": steps,
    }
    return validate_typed_plan(
        typed_plan,
        task_id="eprj3-revision",
        attempt=1,
        allowed_capabilities=list(_TYPED_CAPABILITY_SPECS),
        capability_specs=_TYPED_CAPABILITY_SPECS,
        max_budget=max(20, len(steps)),
    )


def propose_eprj3_revision(project_dir: str | Path, operations: list[dict[str, Any]]) -> dict[str, Any]:
    """Propose a bounded, approval-gated revision plan for an .eprj3 project."""
    project = load_eprj3_project(project_dir)
    base_sha256 = project["manifest_sha256"]
    enriched = _validate_and_enrich_operations(project, operations)
    typed = _build_and_validate_typed_plan(enriched)

    plan_core = {
        "schema": _PLAN_SCHEMA,
        "base_sha256": base_sha256,
        "operations": enriched,
    }
    plan_sha256 = _canonical_sha256(plan_core)
    return {
        **plan_core,
        "plan_sha256": plan_sha256,
        "status": "pending_approval",
        "typed_plan": typed,
        "approval_hint": f"APPROVE:{plan_sha256}",
    }


def _find_component_id_by_ref(records: list[dict[str, Any]], ref: str, doc_type: str) -> str | None:
    in_target_doc = False
    comp_ids: set[str] = set()
    matched_id: str | None = None
    for rec in records:
        if rec["type"] == "DOCHEAD":
            payload = rec["payload"] if isinstance(rec["payload"], dict) else {}
            in_target_doc = payload.get("docType") == doc_type
            continue
        if not in_target_doc:
            continue
        if rec["type"] == "COMPONENT":
            cid = rec["header"].get("id")
            if isinstance(cid, str):
                comp_ids.add(cid)
        elif rec["type"] == "ATTR" and isinstance(rec["payload"], dict):
            parent_id = rec["payload"].get("parentId")
            if (
                parent_id in comp_ids
                and rec["payload"].get("key") == "Designator"
                and str(rec["payload"].get("value") or "").strip() == ref
            ):
                matched_id = parent_id
    return matched_id


def _apply_ops_to_stream(records: list[dict[str, Any]], ops: list[dict[str, Any]], doc_type: str) -> list[dict[str, Any]]:
    for op in ops:
        ref = op["ref"]
        comp_id = _find_component_id_by_ref(records, ref, doc_type)
        if comp_id is None:
            raise ValueError(f"component {ref!r} not found in {doc_type} stream")

        if op["op"] == "set_component_footprint":
            updated = False
            for rec in records:
                if (
                    rec["type"] == "ATTR"
                    and isinstance(rec["payload"], dict)
                    and rec["payload"].get("parentId") == comp_id
                    and rec["payload"].get("key") == "Footprint"
                ):
                    rec["payload"]["value"] = op["after"]
                    updated = True
                elif (
                    rec["type"] == "COMPONENT"
                    and rec["header"].get("id") == comp_id
                    and isinstance(rec["payload"], dict)
                    and isinstance(rec["payload"].get("attrs"), dict)
                    and rec["payload"]["attrs"].get("FootprintName")
                ):
                    rec["payload"]["attrs"]["FootprintName"] = json.dumps(
                        {"name": op["after"], "uuid": op["after"], "source": ""},
                        separators=(",", ":"),
                        ensure_ascii=False,
                    )
            if not updated:
                raise ValueError(f"Footprint ATTR not found for {ref!r}")

        elif op["op"] == "set_component_value":
            updated = False
            for key_name in ("Value", "Name"):
                for rec in records:
                    if (
                        rec["type"] == "ATTR"
                        and isinstance(rec["payload"], dict)
                        and rec["payload"].get("parentId") == comp_id
                        and rec["payload"].get("key") == key_name
                    ):
                        rec["payload"]["value"] = op["after"]
                        updated = True
                if updated:
                    break
            if not updated:
                raise ValueError(f"Value/Name ATTR not found for {ref!r}")

        elif op["op"] == "set_pcb_pad_net":
            pad = op["pad"]
            new_net = op["after"]
            updated = False
            net_id = json.dumps(["NET", new_net], separators=(",", ":"), ensure_ascii=False)
            has_net_rec = any(
                rec["type"] == "NET" and rec["header"].get("id") == net_id
                for rec in records
            )
            for rec in records:
                if rec["type"] == "PAD_NET" and isinstance(rec["header"].get("id"), str):
                    try:
                        parsed = json.loads(rec["header"]["id"])
                    except json.JSONDecodeError:
                        continue
                    if (
                        isinstance(parsed, list)
                        and len(parsed) >= 3
                        and str(parsed[1]) == comp_id
                        and str(parsed[2]) == pad
                    ):
                        if not isinstance(rec["payload"], dict):
                            rec["payload"] = {}
                        rec["payload"]["padNet"] = new_net
                        updated = True
            if not updated:
                raise ValueError(f"PAD_NET record not found for {ref}.{pad}")
            if new_net and not has_net_rec:
                insert_idx = next(
                    (i for i, rec in enumerate(records) if rec["type"] == "PAD_NET"),
                    len(records),
                )
                records.insert(
                    insert_idx,
                    {
                        "line": 0,
                        "type": "NET",
                        "header": {"type": "NET", "ticket": 999, "id": net_id},
                        "payload": {
                            "netType": None,
                            "specialColor": None,
                            "retLine": True,
                            "differentialName": None,
                            "isPositiveNet": False,
                            "equalLengthGroupName": None,
                        },
                    },
                )
    return records


def apply_eprj3_revision(
    source_dir: str | Path,
    target_dir: str | Path,
    plan: dict[str, Any],
    *,
    approval_token: str,
    post_validator: Callable[[Path], Any] | None = None,
    simulate_failure: bool = False,
) -> dict[str, Any]:
    """Apply an approved revision plan to target_dir with atomic backup & rollback."""
    src = Path(source_dir).resolve(strict=True)
    dst = Path(target_dir).resolve()
    if dst == src:
        raise ValueError("target_dir must be distinct from source_dir")
    if not isinstance(plan, dict) or plan.get("schema") != _PLAN_SCHEMA:
        raise ValueError("invalid revision plan schema")

    expected_plan_sha = _canonical_sha256({
        "schema": plan["schema"],
        "base_sha256": plan["base_sha256"],
        "operations": plan["operations"],
    })
    if plan.get("plan_sha256") != expected_plan_sha:
        raise ValueError("plan_sha256 mismatch; plan may be tampered")
    if approval_token != f"APPROVE:{expected_plan_sha}":
        raise ValueError("invalid approval_token")

    actual_base_sha = project_manifest_sha256(src)
    if actual_base_sha != plan["base_sha256"]:
        raise ValueError(f"source_dir sha256 mismatch: expected {plan['base_sha256']}, got {actual_base_sha}")

    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)

    with tempfile.TemporaryDirectory() as backup_root:
        backup_dir = Path(backup_root) / "backup"
        shutil.copytree(dst, backup_dir)
        try:
            project = load_eprj3_project(dst)
            sch_ops = [op for op in plan["operations"] if op["side"] == "schematic"]
            pcb_ops = [op for op in plan["operations"] if op["side"] == "pcb"]

            if sch_ops:
                for rel_sch in project["schematic_files"]:
                    spath = dst / rel_sch
                    recs = parse_record_stream(_read_clean_utf8(spath), source_name=rel_sch)
                    updated_recs = _apply_ops_to_stream(recs, sch_ops, "SCH_PAGE")
                    content = "\n".join(format_record(r["header"], r["payload"]) for r in updated_recs) + "\n"
                    spath.write_bytes(content.encode("utf-8"))

            if pcb_ops:
                for rel_pcb in project["pcb_files"]:
                    ppath = dst / rel_pcb
                    recs = parse_record_stream(_read_clean_utf8(ppath), source_name=rel_pcb)
                    updated_recs = _apply_ops_to_stream(recs, pcb_ops, "PCB")
                    content = "\n".join(format_record(r["header"], r["payload"]) for r in updated_recs) + "\n"
                    ppath.write_bytes(content.encode("utf-8"))

            load_eprj3_project(dst)
            if post_validator is not None:
                post_validator(dst)
            if simulate_failure:
                raise RuntimeError("simulated post-apply validation failure")

            result_sha256 = project_manifest_sha256(dst)
            if project_manifest_sha256(src) != actual_base_sha:
                raise RuntimeError("source_dir unexpectedly modified")

            return {
                "schema": "m6-eprj3-revision-result-v1",
                "status": "applied",
                "base_sha256": actual_base_sha,
                "plan_sha256": expected_plan_sha,
                "result_sha256": result_sha256,
                "source_dir": str(src),
                "target_dir": str(dst),
                "applied_operations": len(plan["operations"]),
            }
        except Exception as exc:
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(backup_dir, dst)
            restored_sha = project_manifest_sha256(dst)
            source_sha_after = project_manifest_sha256(src)
            if restored_sha != actual_base_sha or source_sha_after != actual_base_sha:
                raise RuntimeError("rollback integrity verification failed") from exc
            return {
                "schema": "m6-eprj3-revision-result-v1",
                "status": "rolled_back",
                "base_sha256": actual_base_sha,
                "plan_sha256": expected_plan_sha,
                "result_sha256": restored_sha,
                "source_sha256": source_sha_after,
                "target_dir": str(dst),
                "error": str(exc),
            }
