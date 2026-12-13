"""Subprocess CLI provider adapter with scrubbed environment and strict single-action JSON."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
from typing import Any, Callable

_SUPPORTED_PROVIDERS = frozenset({"mock", "claude-cli", "codex-cli", "agy-cli", "gemini-cli", "stdio-json"})
_SCRUB_ENV_KEYS = (
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
)


def validate_single_action(action: Any) -> dict[str, Any]:
    """Enforce single-action JSON: either {'tool': str, 'arguments': dict} or {'final': str}."""
    if not isinstance(action, dict):
        raise ValueError("provider output must be a JSON object")
    keys = set(action)
    if keys == {"final"}:
        if not isinstance(action["final"], str):
            raise ValueError("'final' action value must be a string")
        return {"final": action["final"]}
    if keys == {"tool", "arguments"}:
        if not isinstance(action["tool"], str) or not action["tool"].strip():
            raise ValueError("'tool' must be a non-empty string")
        if not isinstance(action["arguments"], dict):
            raise ValueError("'arguments' must be a JSON object")
        return {"tool": action["tool"], "arguments": action["arguments"]}
    raise ValueError(f"invalid single-action keys: {sorted(keys)}")


def _parse_action_stdout(raw_stdout: str) -> dict[str, Any]:
    text = raw_stdout.strip()
    if not text:
        raise ValueError("CLI provider returned empty stdout")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"CLI provider returned invalid JSON: {exc}") from exc
    if isinstance(parsed, dict):
        for wrapper_key in ("result", "response"):
            if wrapper_key in parsed and isinstance(parsed[wrapper_key], str):
                inner = parsed[wrapper_key].strip()
                if inner.startswith("```"):
                    lines = inner.splitlines()
                    if len(lines) >= 3 and lines[-1].strip() == "```":
                        inner = "\n".join(lines[1:-1]).strip()
                try:
                    parsed = json.loads(inner)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"CLI provider wrapped {wrapper_key} is not valid action JSON: {exc}") from exc
                break
    return validate_single_action(parsed)


def _scrubbed_env() -> dict[str, str]:
    env = dict(os.environ)
    for key in _SCRUB_ENV_KEYS:
        env.pop(key, None)
    return env


def _build_command(
    provider_name: str,
    *,
    model: str | None = None,
    command: list[str] | str | None = None,
) -> list[str]:
    if command is not None:
        cmd = shlex.split(command) if isinstance(command, str) else list(command)
        if not cmd:
            raise ValueError("custom command must not be empty")
        return cmd
    if provider_name == "claude-cli":
        cmd = ["claude", "-p", "--output-format", "json"]
        if model:
            cmd.extend(["--model", model])
        return cmd
    if provider_name == "codex-cli":
        cmd = ["codex", "exec", "--json"]
        if model:
            cmd.extend(["--model", model])
        return cmd
    if provider_name == "agy-cli":
        cmd = ["agy", "--disable-slash-commands", "--output-format", "json"]
        if model:
            cmd.extend(["--model", model])
        return cmd
    if provider_name == "gemini-cli":
        cmd = ["gemini", "-o", "json"]
        if model:
            cmd.extend(["--model", model])
        return cmd
    raise ValueError(f"provider {provider_name!r} requires an explicit command")


def make_cli_provider(
    provider_name: str,
    *,
    model: str | None = None,
    command: list[str] | str | None = None,
    timeout: int = 60,
) -> Callable[[str, list[dict[str, Any]], list[dict[str, Any]]], dict[str, Any]]:
    """Create a provider callback for `factory_core.workflow.run_workflow`."""
    if provider_name not in _SUPPORTED_PROVIDERS:
        raise ValueError(f"unsupported CLI provider: {provider_name!r}")

    if provider_name == "mock":
        def mock_cli_provider(task: str, tools: list[dict[str, Any]], events: list[dict[str, Any]]) -> dict[str, Any]:
            used = {ev.get("action", {}).get("tool") for ev in events if ev.get("ok")}
            for preferred in ("eprj3_audit", "eprj3_consistency", "audit"):
                if any(t["name"] == preferred for t in tools) and preferred not in used:
                    return {"tool": preferred, "arguments": {}}
            return {"final": f"Mock CLI review completed for task: {task}"}
        return mock_cli_provider

    cmd = _build_command(provider_name, model=model, command=command)

    def subprocess_provider(task: str, tools: list[dict[str, Any]], events: list[dict[str, Any]]) -> dict[str, Any]:
        payload = json.dumps(
            {
                "task": task,
                "tools": tools,
                "prior_tool_events": events,
                "response_contract": "Return exactly one JSON object: {\"tool\": ..., \"arguments\": ...} or {\"final\": ...}",
            },
            ensure_ascii=False,
        )
        if provider_name == "agy-cli":
            proc = subprocess.run(
                [*cmd, f"-p={payload}"],
                capture_output=True,
                text=True,
                timeout=timeout,
                env=_scrubbed_env(),
                check=False,
            )
        else:
            proc = subprocess.run(
                cmd,
                input=payload,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=_scrubbed_env(),
                check=False,
            )
        if proc.returncode != 0:
            raise ValueError(f"CLI provider {provider_name} exited with {proc.returncode}: {proc.stderr.strip()}")
        return _parse_action_stdout(proc.stdout)

    return subprocess_provider
