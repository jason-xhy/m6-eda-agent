"""Provider-neutral bounded tool loop; no network or write tools."""
from copy import deepcopy
from m6eda.connectivity import compare_nets
from m6eda.audit import audit
from m6eda.plan import digest, propose_footprint

TOOLS = [
    {"name":"connectivity","description":"Compare supplied normalized net partitions; coverage must be verified externally","parameters":{"type":"object","properties":{},"additionalProperties":False}},
    {"name":"audit","description":"Review normalized components","parameters":{"type":"object","properties":{},"additionalProperties":False}},
    {"name":"plan","description":"Propose a footprint change, never execute","parameters":{"type":"object","properties":{"side":{"type":"string","enum":["schematic","pcb"]},"ref":{"type":"string"},"footprint":{"type":"string"}},"required":["side","ref","footprint"],"additionalProperties":False}}
]

def dispatch(project, name, args):
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    if name == "connectivity" and not args:
        if "schematic_nets" not in project or "pcb_nets" not in project:
            raise ValueError("net data unavailable")
        return {"verification":"normalized-partitions-only","differences":compare_nets(project["schematic_nets"],project["pcb_nets"])}
    if name == "audit" and not args:
        return {"findings":audit(project)}
    if name == "plan" and set(args) == {"side","ref","footprint"} and all(isinstance(v,str) for v in args.values()):
        return propose_footprint(project,args["side"],args["ref"],args["footprint"])
    raise ValueError("unknown tool or invalid arguments")

def run(project, task, provider, max_steps=5):
    """Provider callback receives task, tool schemas and prior events; returns one action."""
    if type(max_steps) is not int or not 1 <= max_steps <= 20:
        raise ValueError("invalid step limit")
    project = deepcopy(project)
    base = digest(project)
    events = []
    for _ in range(max_steps):
        action = provider(task, deepcopy(TOOLS), deepcopy(events))
        if not isinstance(action, dict):
            raise ValueError("invalid provider response")
        if set(action) == {"final"} and isinstance(action["final"], str):
            return {"status":"finished","base_sha256":base,"events":events,"model_text_unverified":action["final"]}
        if set(action) != {"tool","arguments"}:
            raise ValueError("invalid action")
        try:
            result = dispatch(project,action["tool"],action["arguments"])
            event = {"action":deepcopy(action),"ok":True,"result":result}
        except (ValueError, TypeError, KeyError) as exc:
            event = {"action":deepcopy(action),"ok":False,"error":str(exc)}
        events.append(event)
    return {"status":"step_limit","base_sha256":base,"events":events}
