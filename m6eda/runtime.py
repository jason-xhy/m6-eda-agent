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


def run_eprj3_agent(
    project_dir,
    task,
    *,
    provider_name="mock",
    model=None,
    command=None,
    max_steps=5,
    allowed_tools=None,
):
    """Run a bounded agent workflow over an .eprj3 project using factory_core.workflow.run_workflow."""
    from factory_core.workflow import run_workflow
    from m6eda.capabilities import eprj3_tools
    from m6eda.cli_provider import make_cli_provider

    bundle = eprj3_tools(project_dir)
    tools = bundle["tools"]
    selected = [t["name"] for t in tools] if allowed_tools is None else list(allowed_tools)
    provider = make_cli_provider(provider_name, model=model, command=command)
    policy_obj = {"schema": "m6-eprj3-policy-v1", "allowed_tools": sorted(selected), "max_steps": max_steps}
    result = run_workflow(
        task,
        provider,
        capabilities=tools,
        allowed_tools=selected,
        max_steps=max_steps,
        invoke=bundle["invoke"],
        base_sha256=bundle["base_sha256"],
        policy_sha256=fingerprint(policy_obj),
    )
    return {
        "schema": "m6-eprj3-agent-run-v1",
        "provider": provider_name,
        "base_sha256": bundle["base_sha256"],
        "capability_schema_sha256": fingerprint(tools),
        "task_sha256": fingerprint(task),
        "result": result,
    }
