"""Explicit composition root. Only synthetic execution is enabled today."""
import json
from functools import partial
from pathlib import Path
from m6eda.config import load_config
from m6eda.agent import run
from m6eda.capabilities import TOOLS
from m6eda.evidence import fingerprint

def mock_provider(task,tools,events, *, generated=()):
    if events:
        return {"final":"Synthetic rehearsal completed; inspect tool events."}
    for tool in tools:
        if tool['name'] in generated:
            return {'tool': tool['name'], 'arguments': {}}
    if any(t["name"]=="audit" for t in tools):
        return {"tool":"audit","arguments":{}}
    return {"final":"No audit capability enabled."}

def execute(config_path,data_path,task, *, registry=None):
    """Run with a snapshot of capabilities approved by the local host."""
    generated = {} if registry is None else registry.snapshot()
    config,policy=load_config(config_path, registered=generated)
    if config["provider"]!="mock" or config["adapter"]!="synthetic" or config["model"]!="synthetic-test":
        raise ValueError("selected runtime not implemented; no fallback")
    project=json.loads(Path(data_path).read_text(encoding="utf-8"))
    provider = partial(mock_provider, generated=generated)
    result=run(project,task,provider,policy=policy,generated=generated)
    schemas = [*TOOLS, *(entry.schema() for entry in generated.values())]
    return {"verification":"synthetic-only","config_sha256":fingerprint(config),
            "capability_schema_sha256":fingerprint(schemas),"task_sha256":fingerprint(task),
            "config":config,"policy":policy,"result":result}
