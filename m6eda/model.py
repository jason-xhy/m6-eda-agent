def validate(project):
    if not isinstance(project, dict):
        raise ValueError("project must be an object")
    for side in ("schematic", "pcb"):
        if not isinstance(project.get(side), list):
            raise ValueError(f"{side} must be a list")
        for i, row in enumerate(project[side]):
            if not isinstance(row, dict):
                raise ValueError(f"{side}[{i}] must be an object")
            for field in ("ref", "footprint"):
                if not isinstance(row.get(field), str):
                    raise ValueError(f"{side}[{i}].{field} must be a string")
    return project
