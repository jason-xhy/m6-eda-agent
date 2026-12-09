"""Explicit composition root. Only synthetic execution is enabled today."""
import json
from pathlib import Path
from m6eda.config import load_config
from m6eda.agent import run
from m6eda.capabilities import TOOLS
from m6eda.evidence import fingerprint

def mock_provider(task,tools,events):
    if events:
        return {"final":"Synthetic rehearsal completed; inspect tool events."}
    if any(t["name"]=="audit" for t in tools):
        return {"tool":"audit","arguments":{}}
    return {"final":"No audit capability enabled."}

def execute(config_path,data_path,task):
    config,policy=load_config(config_path)
    if config["provider"]!="mock" or config["adapter"]!="synthetic" or config["model"]!="synthetic-test":
        raise ValueError("selected runtime not implemented; no fallback")
    project=json.loads(Path(data_path).read_text(encoding="utf-8"))
    result=run(project,task,mock_provider,policy=policy)
    return {"verification":"synthetic-only","config_sha256":fingerprint(config),
            "capability_schema_sha256":fingerprint(TOOLS),"task_sha256":fingerprint(task),
            "config":config,"policy":policy,"result":result}
