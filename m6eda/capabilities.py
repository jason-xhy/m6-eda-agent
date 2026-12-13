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


EPRJ3_TOOLS = [
    {
        "name": "eprj3_audit",
        "description": "Audit an .eprj3 project for component, value, footprint, and presence defects",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "eprj3_consistency",
        "description": "Compare schematic vs PCB components, footprints, and pin-to-pad nets in an .eprj3 project",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "eprj3_propose_revision",
        "description": "Propose an approval-gated .eprj3 revision plan without modifying files",
        "parameters": {
            "type": "object",
            "properties": {"operations": {"type": "array"}},
            "required": ["operations"],
            "additionalProperties": False,
        },
    },
]


def eprj3_tools(project_dir):
    """Return read-only/proposal-only tool schemas and bounded dispatcher for an .eprj3 project."""
    from m6eda.eprj3 import audit_eprj3, check_eprj3_consistency, project_manifest_sha256
    from m6eda.eprj3_revision import propose_eprj3_revision

    base_sha256 = project_manifest_sha256(project_dir)

    def invoke(name, args):
        if not isinstance(args, dict):
            raise ValueError("arguments must be an object")
        if name == "eprj3_audit" and not args:
            return audit_eprj3(project_dir)
        if name == "eprj3_consistency" and not args:
            return check_eprj3_consistency(project_dir)
        if name == "eprj3_propose_revision" and set(args) == {"operations"}:
            return propose_eprj3_revision(project_dir, args["operations"])
        raise ValueError("unknown eprj3 tool or invalid arguments")

    return {
        "base_sha256": base_sha256,
        "tools": [dict(t) for t in EPRJ3_TOOLS],
        "invoke": invoke,
    }

