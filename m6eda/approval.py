"""Local simulation approval binding, not identity authentication."""
from m6eda.evidence import fingerprint
from m6eda.simulate import simulate

def record_decision(plan, reviewer, approved):
    if not isinstance(reviewer,str) or not reviewer.strip() or type(approved) is not bool:
        raise ValueError("explicit reviewer and boolean decision required")
    return {"scope":"simulation-only","plan_sha256":fingerprint(plan),"reviewer":reviewer,"approved":approved}

def approved_simulation(project,plan,decision):
    if decision.get("scope") != "simulation-only" or decision.get("approved") is not True:
        raise ValueError("simulation not approved")
    if decision.get("plan_sha256") != fingerprint(plan):
        raise ValueError("approval does not match plan")
    if not isinstance(decision.get("reviewer"),str) or not decision["reviewer"].strip():
        raise ValueError("reviewer required")
    return simulate(project,plan)
