"""Hard-coded capability boundary; no network or write tools."""
from m6eda.connectivity import compare_nets
from m6eda.audit import audit
from m6eda.plan import propose_footprint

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
