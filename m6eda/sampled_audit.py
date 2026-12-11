"""Review component presence within a pinned CLI page and board sample."""

import hashlib
import json

from m6eda.agent import run


def _provider(task, tools, events):
    if events:
        return {"final": "Component audit completed."}
    return {"tool": "audit", "arguments": {}}


def audit_sample(path, approved_sha256):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != approved_sha256:
        raise ValueError("conversion does not match the independent pin")
    conversion = json.loads(raw)
    sample = conversion["snapshot"]
    if (conversion["schema"] != "m6-cli-readback-v1" or sample["source"] != "cli"
            or sample["coverage"] != "partial"
            or sample["revision"] != f"sha256:{conversion['raw_sha256']}"):
        raise ValueError("expected a partial CLI conversion")
    binding = conversion["binding"]
    for object_key, tab_key in (("sheet", "schTab"), ("board", "pcbTab")):
        object_id, tab = binding[object_key], binding[tab_key]
        if not object_id or not isinstance(tab, str) or not tab.startswith(f"{object_id}@"):
            raise ValueError("sample page and board binding required")
    result = run(sample["project"], {"objective": "Audit component presence within the sample"},
                 _provider, policy={"schema": "m6-policy-v1", "allowed_tools": ["audit"], "max_steps": 2})
    if result["status"] != "finished" or len(result["events"]) != 1 or not result["events"][0]["ok"]:
        raise ValueError("sampled component audit did not finish")
    if any(row["rule"] in ("duplicate_ref", "missing_field")
           for row in result["events"][0]["result"]["findings"]):
        raise ValueError("ambiguous sampled component identity")
    return {
        "schema": "m6-sampled-component-audit-v1",
        "input_sha256": approved_sha256,
        "source_sha256": conversion["raw_sha256"],
        "binding": binding,
        "scope": "sampled_page_and_board",
        "connectivity_coverage": {
            "schematic_connectivity": "unobserved",
            "pcb_connectivity": "sampled_pad_net_assignments" if any(
                pad.get("net") for row in sample["project"]["pcb"] for pad in row.get("pads", [])
            ) else "unobserved",
        },
        "workflow": result,
    }
