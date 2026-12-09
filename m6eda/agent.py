"""Provider-neutral orchestration, separate from capabilities and policy."""
from copy import deepcopy
from m6eda.capabilities import TOOLS, dispatch
from m6eda.policy import default_policy, validate_policy
from m6eda.plan import digest
from m6eda.evidence import fingerprint

def run(project, task, provider, max_steps=5, *, policy=None):
    """Provider callback receives task, tool schemas and prior events; returns one action."""
    policy = default_policy(max_steps) if policy is None else validate_policy(policy)
    allowed = set(policy["allowed_tools"])
    tools = [t for t in TOOLS if t["name"] in allowed]
    policy_hash = fingerprint(policy)
    project = deepcopy(project)
    base = digest(project)
    events = []
    for _ in range(policy['max_steps']):
        action = provider(task, deepcopy(tools), deepcopy(events))
        if not isinstance(action, dict):
            raise ValueError("invalid provider response")
        if set(action) == {"final"} and isinstance(action["final"], str):
            return {"status":"finished","base_sha256":base,"policy_sha256":policy_hash,"events":events,"model_text_unverified":action["final"]}
        if set(action) != {"tool","arguments"}:
            raise ValueError("invalid action")
        try:
            if action["tool"] not in allowed:
                raise ValueError("tool denied by policy")
            result = dispatch(project,action["tool"],action["arguments"])
            event = {"action":deepcopy(action),"ok":True,"result":result}
        except (ValueError, TypeError, KeyError) as exc:
            event = {"action":deepcopy(action),"ok":False,"error":str(exc)}
        events.append(event)
    return {"status":"step_limit","base_sha256":base,"policy_sha256":policy_hash,"events":events}
