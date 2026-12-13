"""Deterministic EDA named-connectivity semantic checker (application layer only).

This module bridges m6eda.named_connectivity.compare_observations into the
project-agnostic F003 semantic gate without introducing any m6eda imports into
factory_core, mac_companion, mac_orchestrator, d004_contract, or f006_export.
"""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
from collections.abc import Callable
from pathlib import Path

from factory_core.result import ResultBinding
from m6eda.named_connectivity import compare_observations

EDA_NAMED_CONNECTIVITY = "m6eda.named_connectivity"
EDA_NAMED_CONNECTIVITY_VERSION = "1"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_REQUIRED_INPUTS = frozenset({"schematic_sha256", "pcb_sha256", "allow_unobserved"})


def named_connectivity_checker(
    read_artifact: Callable[[str], bytes],
) -> Callable[[ResultBinding, bytes, dict], dict]:
    """Build a deterministic EDA netlist connectivity checker for F003 evaluation."""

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
        if contract.get("checker_version") != EDA_NAMED_CONNECTIVITY_VERSION:
            return _verdict(binding, body, contract, "unavailable", ["unsupported checker_version"])
        inputs = contract.get("inputs")
        if not isinstance(inputs, dict) or set(inputs) != _REQUIRED_INPUTS:
            return _verdict(binding, body, contract, "unavailable", ["invalid EDA contract inputs"])
        sch_sha = inputs["schematic_sha256"]
        pcb_sha = inputs["pcb_sha256"]
        allow_unobserved = inputs["allow_unobserved"]
        if (not all(isinstance(v, str) for v in (sch_sha, pcb_sha, allow_unobserved))
                or not (_SHA256.fullmatch(sch_sha) and _SHA256.fullmatch(pcb_sha))
                or allow_unobserved not in {"true", "false"}):
            return _verdict(binding, body, contract, "unavailable", ["invalid EDA contract input format"])

        loaded: dict[str, bytes] = {}
        for label, digest in (("schematic", sch_sha), ("pcb", pcb_sha)):
            try:
                raw = read_artifact(digest)
            except Exception as exc:
                return _verdict(
                    binding, body, contract, "unavailable",
                    [f"{label} artifact read failed: {type(exc).__name__}"],
                )
            if not isinstance(raw, bytes) or hashlib.sha256(raw).hexdigest() != digest:
                return _verdict(binding, body, contract, "unavailable", [f"{label} artifact digest mismatch"])
            loaded[label] = raw

        try:
            with tempfile.TemporaryDirectory() as td:
                sch_path = Path(td) / "schematic.json"
                pcb_path = Path(td) / "pcb.json"
                sch_path.write_bytes(loaded["schematic"])
                pcb_path.write_bytes(loaded["pcb"])
                expected = compare_observations(sch_path, pcb_path)
        except Exception as exc:
            return _verdict(
                binding, body, contract, "unavailable",
                [f"EDA oracle failed: {type(exc).__name__}"],
            )

        try:
            actual = json.loads(body.decode("utf-8"))
        except Exception:
            return _verdict(binding, body, contract, "mismatch", ["submitted result body is not valid UTF-8 JSON"])
        if actual != expected:
            return _verdict(
                binding, body, contract, "mismatch",
                ["submitted report differs from deterministic compare_observations oracle"],
            )

        endpoints = expected["endpoints"]
        if not endpoints:
            return _verdict(binding, body, contract, "mismatch", ["no observed connectivity endpoints"])
        mismatches = [ep for ep in endpoints if ep["verdict"] == "mismatch"]
        if mismatches:
            first = mismatches[0]
            loc = f"{first['ref']}.{first['physical_number']}"[:200]
            return _verdict(
                binding, body, contract, "mismatch",
                [f"{len(mismatches)} net mismatch(es), first at {loc}"],
            )
        unobserved = [ep for ep in endpoints if ep["verdict"] == "unobserved"]
        if allow_unobserved == "false" and unobserved:
            return _verdict(
                binding, body, contract, "mismatch",
                [f"{len(unobserved)} unobserved endpoint(s) disallowed by contract"],
            )
        return _verdict(
            binding, body, contract, "match",
            [f"all {len(endpoints)} observed endpoints satisfy named connectivity contract"],
        )

    return check
