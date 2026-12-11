"""Run a bounded provider loop using capabilities supplied by the caller."""

from copy import deepcopy


def run_workflow(task, provider, *, capabilities, allowed_tools, max_steps,
                 invoke, base_sha256, policy_sha256):
    """Run using a trusted capability registry and a prevalidated policy."""
    selected = set(allowed_tools)
    tools = [tool for tool in capabilities if tool["name"] in selected]
    allowed = {tool["name"] for tool in tools}
    events = []
    evidence = {
        "base_sha256": base_sha256,
        "policy_sha256": policy_sha256,
        "events": events,
    }
    for _ in range(max_steps):
        action = provider(task, deepcopy(tools), deepcopy(events))
        if not isinstance(action, dict):
            raise ValueError("invalid provider response")
        if set(action) == {"final"} and isinstance(action["final"], str):
            return {"status": "finished", **evidence, "model_text_unverified": action["final"]}
        if set(action) != {"tool", "arguments"}:
            raise ValueError("invalid action")
        try:
            if action["tool"] not in allowed:
                raise ValueError("tool denied by policy")
            result = invoke(action["tool"], action["arguments"])
            event = {"action": deepcopy(action), "ok": True, "result": result}
        except (ValueError, TypeError, KeyError) as exc:
            event = {"action": deepcopy(action), "ok": False, "error": str(exc)}
        events.append(event)
    return {"status": "step_limit", **evidence}
