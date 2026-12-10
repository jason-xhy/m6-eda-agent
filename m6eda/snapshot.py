"""Evidence envelope for normalized data; never infer full coverage from a probe."""
from collections import Counter
from m6eda.model import validate

def snapshot(source, revision, coverage, project):
    if source not in ("synthetic", "web", "cli"):
        raise ValueError("unknown source")
    if not isinstance(revision, str) or not revision.strip():
        raise ValueError("revision required")
    if coverage not in ("partial", "complete"):
        raise ValueError("unknown coverage")
    validate(project)
    return {"source": source, "revision": revision, "coverage": coverage, "project": project}

def compare(before, after):
    """Compare complete normalized snapshots of the same declared revision."""
    for item in (before, after):
        snapshot(item["source"], item["revision"], item["coverage"], item["project"])
        if item["coverage"] != "complete":
            raise ValueError("partial coverage cannot establish equivalence")
    if before["revision"] != after["revision"]:
        raise ValueError("revision mismatch")
    result = {}
    for side in ("schematic", "pcb"):
        a, b = (Counter((r["ref"], r["footprint"]) for r in s["project"][side]) for s in (before, after))
        result[side] = {"removed": sorted((a-b).elements()), "added": sorted((b-a).elements())}
    return result

def summarize_web_probe(report):
    """Preserve unknown fields and partial coverage; not an audit-ready snapshot."""
    if report.get("schema") != "m6-web-probe-v1":
        raise ValueError("unsupported probe schema")
    result = {}
    for side in ("schematic", "pcb"):
        entry = report["results"][side]
        if entry.get("ok") is not True:
            result[side] = {"available": False}
            continue
        rows = entry["components"]
        if not isinstance(rows, list) or entry["count"] != len(rows):
            raise ValueError("probe count mismatch")
        refs = [row["ref"] for row in rows]
        if any(ref is not None and not isinstance(ref, str) for ref in refs):
            raise ValueError("invalid ref")
        result[side] = {"available": True, "refs": refs}
    return {"source": "web", "coverage": "partial", "results": result}
