"""Provider-neutral orchestration, separate from capabilities and policy."""
from copy import deepcopy
from functools import partial

from factory_core.workflow import run_workflow
from m6eda.capabilities import TOOLS, dispatch
from m6eda.policy import default_policy, validate_policy
from m6eda.plan import digest
from m6eda.evidence import fingerprint

def run(project, task, provider, max_steps=5, *, policy=None):
    """Provider callback receives task, tool schemas and prior events; returns one action."""
    policy = default_policy(max_steps) if policy is None else validate_policy(policy)
    policy_hash = fingerprint(policy)
    project = deepcopy(project)
    return run_workflow(
        task, provider, capabilities=TOOLS, allowed_tools=policy["allowed_tools"],
        max_steps=policy["max_steps"], invoke=partial(dispatch, project),
        base_sha256=digest(project), policy_sha256=policy_hash,
    )
