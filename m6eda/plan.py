"""Generate review-only proposals. No EDA writes or command execution."""
import hashlib
import json
from m6eda.model import validate

def digest(project):
    validate(project)
    return hashlib.sha256(json.dumps(project, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()

def propose_footprint(project, side, ref, new_footprint):
    validate(project)
    if side not in ("schematic", "pcb") or not isinstance(new_footprint, str) or not new_footprint.strip():
        raise ValueError("invalid proposal")
    matches = [row for row in project[side] if row["ref"] == ref]
    if len(matches) != 1 or not ref.strip():
        raise ValueError("target must be unique and nonempty")
    return {"schema":"m6-plan-v1","status":"pending_human_review","base_sha256":digest(project),
            "change":{"side":side,"ref":ref,"before":matches[0]["footprint"],"after":new_footprint},
            "execution_supported":False}
