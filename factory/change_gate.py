"""Classify changed paths; unknown paths require explicit human review."""
from pathlib import PurePosixPath

def classify(path):
    if not isinstance(path,str) or not path or path.startswith("/") or "\\" in path or ".." in path.split("/"):
        raise ValueError("invalid repository path")
    if path.startswith(("factory/",".github/")) or path=="AGENTS.md":
        return "governance"
    if path.startswith("config/"):
        return "policy" if path in ("config/review-only.json","config/revision-rehearsal.json") else "configuration"
    if path.startswith("policies/") or path=="m6eda/policy.py":
        return "policy"
    if path.startswith(("examples/","data/","schemas/")) or path in ("m6eda/model.py","m6eda/snapshot.py"):
        return "data"
    if path.startswith(("m6eda/","scripts/","adapters/","capabilities/")):
        return "capability"
    if path.startswith("tests/"):
        return "test"
    if path.startswith("docs/") or path=="README.md":
        return "documentation"
    return "unknown"

def check_changes(paths,declared):
    if not paths:
        raise ValueError("empty change set")
    actual={classify(p) for p in paths}
    if actual!=set(declared):
        raise ValueError("declared layers do not match changes")
    return {"layers":sorted(actual),"human_review_required":bool(actual-{"documentation","test"})}
