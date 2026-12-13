"""Runtime selection only; no secrets or dynamic imports."""
import json
from pathlib import Path
from m6eda.policy import load_policy

def load_config(path, *, registered=()):
    p=Path(path)
    c=json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(c,dict) or set(c)!={"schema","provider","model","adapter","policy"} or c["schema"]!="m6-config-v1":
        raise ValueError("invalid config schema")
    if c["provider"] not in ("mock","openai","xai","claude-cli","codex-cli","agy-cli","stdio-json") or c["adapter"] not in ("synthetic","web","cli"):
        raise ValueError("unsupported selection")
    if not isinstance(c["model"],str) or not c["model"].strip():
        raise ValueError("model required")
    name=c["policy"]
    if not isinstance(name,str) or name not in ("review-only","revision-rehearsal"):
        raise ValueError("unknown policy profile")
    return c,load_policy(p.parent/(name+".json"), registered=registered)
