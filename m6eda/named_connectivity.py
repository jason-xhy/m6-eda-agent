"""Compare observed logical net names by component and physical pin number."""

import hashlib
import json


def _observation(path, identity):
    raw = path.read_bytes()
    document = json.loads(raw)
    if not isinstance(document, list) or len(document) != 1:
        raise ValueError("expected one observed design per netlist")
    design, = document
    if not isinstance(design, dict) or not isinstance(design.get(identity), str):
        raise ValueError(f"expected a {identity} observation")
    nets = design["nets"]
    if not isinstance(nets, list):
        raise ValueError("nets must be a list")
    assignments = {}
    for net in nets:
        name = net["name"]
        pins = net["pins"]
        if not isinstance(name, str) or not name.strip() or not isinstance(pins, list):
            raise ValueError("expected a named net and pin list")
        for pin in pins:
            ref, number = pin["ref"], pin["num"]
            if not all(isinstance(value, str) and value.strip() for value in (ref, number)):
                raise ValueError("expected component and physical pin number")
            key = ref, number
            if key in assignments:
                raise ValueError(f"ambiguous assignment for {ref}.{number}")
            assignments[key] = name
    if identity == "schematic":
        unconnected = design.get("unconnected", [])
        if isinstance(unconnected, list):
            for pin in unconnected:
                if not isinstance(pin, dict):
                    continue
                ref, number = pin.get("ref"), pin.get("num")
                if all(isinstance(value, str) and value.strip() for value in (ref, number)):
                    assignments.setdefault((ref, number), None)
    return assignments, {"design": design[identity], "sha256": hashlib.sha256(raw).hexdigest()}


def compare_observations(schematic_path, pcb_path):
    schematic, schematic_source = _observation(schematic_path, "schematic")
    pcb, pcb_source = _observation(pcb_path, "pcb")
    endpoints = []
    for ref, number in sorted(schematic.keys() | pcb.keys()):
        sch_name, pcb_name = schematic.get((ref, number)), pcb.get((ref, number))
        verdict = "unobserved"
        if sch_name is not None and pcb_name is not None:
            verdict = "match" if sch_name == pcb_name else "mismatch"
        endpoints.append({"ref": ref, "physical_number": number, "sch_net": sch_name,
                          "pcb_net": pcb_name, "verdict": verdict})
    return {"scope": "named_logical_assignment", "schematic_source": schematic_source,
            "pcb_source": pcb_source, "endpoints": endpoints}
