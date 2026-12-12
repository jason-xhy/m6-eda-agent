"""Strict, declarative policy; cannot expand the code capability boundary."""
import json
from pathlib import Path
from m6eda.capabilities import TOOLS

def validate_policy(policy, *, registered=()):
    if not isinstance(policy,dict) or set(policy)!={"schema","allowed_tools","max_steps"} or policy["schema"]!="m6-policy-v1":
        raise ValueError("invalid policy schema")
    names=policy["allowed_tools"]
    known={t["name"] for t in TOOLS}.union(registered)
    if not isinstance(names,list) or not all(isinstance(n,str) and n in known for n in names) or len(set(names))!=len(names):
        raise ValueError("invalid capability selection")
    steps=policy["max_steps"]
    if type(steps) is not int or not 1<=steps<=20:
        raise ValueError("invalid step limit")
    return {"schema":"m6-policy-v1","allowed_tools":sorted(names),"max_steps":steps}

def load_policy(path, *, registered=()):
    return validate_policy(json.loads(Path(path).read_text(encoding="utf-8")),
                           registered=registered)

def default_policy(max_steps=5):
    return validate_policy({"schema":"m6-policy-v1","allowed_tools":[t["name"] for t in TOOLS],"max_steps":max_steps})
