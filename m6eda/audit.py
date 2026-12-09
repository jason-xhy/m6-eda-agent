from m6eda.model import validate
from collections import Counter
def audit(project):
    """Audit normalized synthetic or verified exported data, not native EDA files."""
    validate(project)
    findings = []
    for side in ("schematic", "pcb"):
        rows = project[side]
        counts = Counter(row["ref"] for row in rows)
        for ref, count in sorted(counts.items()):
            if count > 1:
                findings.append({"rule":"duplicate_ref","side":side,"ref":ref})
        for row in rows:
            for field in ("ref","footprint"):
                if not row[field].strip():
                    findings.append({"rule":"missing_field","side":side,"ref":row["ref"],"field":field})
    a,b = ({r["ref"] for r in project[s]} for s in ("schematic","pcb"))
    for ref in sorted(a-b):
        findings.append({"rule":"missing_on_pcb","ref":ref})
    for ref in sorted(b-a):
        findings.append({"rule":"missing_on_schematic","ref":ref})
    return findings
