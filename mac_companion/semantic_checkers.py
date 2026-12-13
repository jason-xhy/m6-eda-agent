"""Deterministic semantic checkers for F003 evaluation.

Deterministic oracle only; model or LLM judgments must not be registered as checkers.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable

from factory_core.result import ResultBinding
from factory_core.semantic import APPROVED_DETERMINISTIC_CHECKERS
from mac_companion import synthetic_lines

SYNTHETIC_LINE_COUNT = "synthetic.line_count"
SYNTHETIC_LINE_COUNT_VERSION = "1"
_ALLOWED_ACTIONS = frozenset({synthetic_lines.NONEMPTY, synthetic_lines.LF_TERMINATED})


def line_count_checker(read_input: Callable[[str], bytes]) -> Callable[[ResultBinding, bytes, dict], dict]:
    """Build a deterministic line-count semantic checker backed by a caller-supplied input reader."""

    def _verdict(binding: ResultBinding, body: bytes, contract: dict, verdict: str, details: list[str]) -> dict:
        return {
            "schema_version": "1",
            "checker_id": contract["checker_id"],
            "checker_version": contract["checker_version"],
            "project_id": binding.project_id,
            "task_id": binding.task_id,
            "attempt": binding.attempt,
            "candidate_commit": binding.candidate,
            "result_sha256": hashlib.sha256(body).hexdigest(),
            "verdict": verdict,
            "details": details,
        }

    def check(binding: ResultBinding, body: bytes, contract: dict) -> dict:
        if contract.get("checker_version") != SYNTHETIC_LINE_COUNT_VERSION:
            return _verdict(binding, body, contract, "unavailable", ["unsupported checker_version"])
        inputs = contract.get("inputs")
        if not isinstance(inputs, dict) or set(inputs) != {"input_sha256", "action"}:
            return _verdict(binding, body, contract, "unavailable", ["invalid contract inputs"])
        input_sha256 = inputs["input_sha256"]
        action = inputs["action"]
        if not isinstance(input_sha256, str) or not isinstance(action, str) or action not in _ALLOWED_ACTIONS:
            return _verdict(binding, body, contract, "unavailable", ["unsupported action"])
        try:
            raw = read_input(input_sha256)
        except Exception as exc:
            return _verdict(binding, body, contract, "unavailable", [f"input read failed: {type(exc).__name__}"])
        if not isinstance(raw, bytes) or hashlib.sha256(raw).hexdigest() != input_sha256:
            return _verdict(binding, body, contract, "unavailable", ["input digest mismatch"])
        try:
            expected = synthetic_lines.expected_result(raw, action)
        except Exception as exc:
            return _verdict(binding, body, contract, "unavailable", [f"oracle failed: {type(exc).__name__}"])
        if body == expected:
            return _verdict(binding, body, contract, "match", ["result matches deterministic count"])
        try:
            exp_count = json.loads(expected.decode("utf-8")).get("count")
        except Exception:
            exp_count = "unknown"
        try:
            act_count = json.loads(body.decode("utf-8")).get("count")
        except Exception:
            act_count = "invalid"
        return _verdict(
            binding, body, contract, "mismatch",
            [f"expected count {exp_count} differs from actual {act_count}"],
        )

    return check
