"""Provider-neutral orchestration, separate from capabilities and policy."""
from copy import deepcopy

from factory_core.workflow import run_workflow
from m6eda.capabilities import TOOLS, dispatch
from m6eda.policy import default_policy, validate_policy
from m6eda.plan import digest
from m6eda.evidence import fingerprint

def run(project, task, provider, max_steps=5, *, policy=None, generated=None):
    """Provider callback receives task, tool schemas and prior events; returns one action."""
    generated = {} if generated is None else generated
    policy = (default_policy(max_steps) if policy is None
              else validate_policy(policy, registered=generated))
    policy_hash = fingerprint(policy)
    project = deepcopy(project)
    capabilities = [*TOOLS, *(entry.schema() for entry in generated.values())]

    def invoke(name, args):
        if name in generated:
            return generated[name].invoke(args)
        return dispatch(project, name, args)

    return run_workflow(
        task, provider, capabilities=capabilities,
        allowed_tools=policy["allowed_tools"], max_steps=policy["max_steps"], invoke=invoke,
        base_sha256=digest(project), policy_sha256=policy_hash,
    )
