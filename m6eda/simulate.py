"""Pure offline simulation; never writes an EDA project."""
from copy import deepcopy
from m6eda.plan import digest, propose_footprint

def simulate(project, plan):
    if plan.get("schema") != "m6-plan-v1" or plan.get("base_sha256") != digest(project):
        raise ValueError("invalid or stale plan")
    change = plan["change"]
    expected = propose_footprint(project, change["side"], change["ref"], change["after"])
    if plan != expected:
        raise ValueError("plan mismatch")
    result = deepcopy(project)
    for row in result[change["side"]]:
        if row["ref"] == change["ref"]:
            row["footprint"] = change["after"]
    return {"verification":"synthetic-simulation-only","before_sha256":digest(project),
            "after_sha256":digest(result),"project":result}
