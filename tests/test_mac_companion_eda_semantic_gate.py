"""Whitebox tests for G6 EDA named-connectivity semantic checker & F005 layering."""
from __future__ import annotations

import ast
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from factory_core.result import ResultBinding
from factory_core.semantic import validate_semantic_verdict
from m6eda.named_connectivity import compare_observations
from m6eda.semantic_checker import (
    EDA_NAMED_CONNECTIVITY,
    EDA_NAMED_CONNECTIVITY_VERSION,
    named_connectivity_checker,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _netlist(identity: str, name: str, nets: list[dict], *, unconnected: list[dict] | None = None) -> bytes:
    doc = {identity: name, "nets": nets}
    if unconnected is not None:
        doc["unconnected"] = unconnected
    return json.dumps([doc], sort_keys=True).encode("utf-8")


def _compare_bytes(sch_raw: bytes, pcb_raw: bytes) -> bytes:
    with tempfile.TemporaryDirectory() as td:
        sp = Path(td) / "sch.json"
        pp = Path(td) / "pcb.json"
        sp.write_bytes(sch_raw)
        pp.write_bytes(pcb_raw)
        return json.dumps(compare_observations(sp, pp), sort_keys=True).encode("utf-8")


class EdaSemanticCheckerTests(unittest.TestCase):
    def setUp(self):
        self.binding = ResultBinding("m6eda", "EDA-SEM-1", 1, "a" * 40)

    def _contract(self, sch_sha: str, pcb_sha: str, allow_unobserved: str = "false") -> dict:
        return {
            "checker_id": EDA_NAMED_CONNECTIVITY,
            "checker_version": EDA_NAMED_CONNECTIVITY_VERSION,
            "inputs": {
                "schematic_sha256": sch_sha,
                "pcb_sha256": pcb_sha,
                "allow_unobserved": allow_unobserved,
            },
        }

    def test_zero_m6eda_imports_in_core_and_runtime_layers(self):
        for pkg in ("factory_core", "mac_companion", "mac_orchestrator", "d004_contract", "f006_export"):
            pkg_dir = REPO_ROOT / pkg
            if not pkg_dir.exists():
                continue
            for py_file in sorted(pkg_dir.rglob("*.py")):
                tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertFalse(
                                alias.name == "m6eda" or alias.name.startswith("m6eda."),
                                f"{py_file} imports {alias.name}",
                            )
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        self.assertFalse(
                            node.module == "m6eda" or node.module.startswith("m6eda."),
                            f"{py_file} imports from {node.module}",
                        )

    def test_match_mismatch_unobserved_forged_and_empty_endpoints(self):
        sch = _netlist("schematic", "board", [{"name": "VCC", "pins": [{"ref": "U1", "num": "1"}]}])
        pcb = _netlist("pcb", "board", [{"name": "VCC", "pins": [{"ref": "U1", "num": "1"}]}])
        body = _compare_bytes(sch, pcb)
        store = {_sha(sch): sch, _sha(pcb): pcb}
        checker = named_connectivity_checker(store.__getitem__)

        res_ok = checker(self.binding, body, self._contract(_sha(sch), _sha(pcb)))
        self.assertEqual(res_ok["verdict"], "match")

        # Forged body differing from oracle -> mismatch
        forged = json.dumps({"scope": "named_logical_assignment", "endpoints": []}).encode("utf-8")
        self.assertEqual(checker(self.binding, forged, self._contract(_sha(sch), _sha(pcb)))["verdict"], "mismatch")
        self.assertEqual(checker(self.binding, b"{not-json", self._contract(_sha(sch), _sha(pcb)))["verdict"], "mismatch")

        # Pin net mismatch -> mismatch
        pcb_bad = _netlist("pcb", "board", [{"name": "GND", "pins": [{"ref": "U1", "num": "1"}]}])
        body_bad = _compare_bytes(sch, pcb_bad)
        store[_sha(pcb_bad)] = pcb_bad
        res_bad = checker(self.binding, body_bad, self._contract(_sha(sch), _sha(pcb_bad)))
        self.assertEqual(res_bad["verdict"], "mismatch")
        self.assertIn("U1.1", res_bad["details"][0])

        # Oversized ref/num must be truncated to keep details[0] <= 500 chars
        long_ref = "U" * 600
        sch_long = _netlist("schematic", "board", [{"name": "VCC", "pins": [{"ref": long_ref, "num": "1"}]}])
        pcb_long = _netlist("pcb", "board", [{"name": "GND", "pins": [{"ref": long_ref, "num": "1"}]}])
        body_long = _compare_bytes(sch_long, pcb_long)
        store[_sha(sch_long)] = sch_long
        store[_sha(pcb_long)] = pcb_long
        c_long = self._contract(_sha(sch_long), _sha(pcb_long))
        res_long = checker(self.binding, body_long, c_long)
        self.assertEqual(res_long["verdict"], "mismatch")
        self.assertLessEqual(len(res_long["details"][0]), 500)
        validate_semantic_verdict(
            res_long, contract=c_long, project_id=self.binding.project_id,
            task_id=self.binding.task_id, attempt=self.binding.attempt,
            candidate_commit=self.binding.candidate, result_sha256=_sha(body_long),
        )

        # Unobserved endpoint -> mismatch when allow_unobserved=false, match when true
        sch_un = _netlist("schematic", "board", [], unconnected=[{"ref": "U1", "num": "2"}])
        pcb_un = _netlist("pcb", "board", [])
        body_un = _compare_bytes(sch_un, pcb_un)
        store[_sha(sch_un)] = sch_un
        store[_sha(pcb_un)] = pcb_un
        self.assertEqual(
            checker(self.binding, body_un, self._contract(_sha(sch_un), _sha(pcb_un), "false"))["verdict"],
            "mismatch",
        )
        self.assertEqual(
            checker(self.binding, body_un, self._contract(_sha(sch_un), _sha(pcb_un), "true"))["verdict"],
            "match",
        )

        # Empty endpoints -> mismatch
        sch_empty = _netlist("schematic", "board", [])
        pcb_empty = _netlist("pcb", "board", [])
        body_empty = _compare_bytes(sch_empty, pcb_empty)
        store[_sha(sch_empty)] = sch_empty
        store[_sha(pcb_empty)] = pcb_empty
        self.assertEqual(
            checker(self.binding, body_empty, self._contract(_sha(sch_empty), _sha(pcb_empty)))["verdict"],
            "mismatch",
        )

    def test_unavailable_on_bad_inputs_io_digest_or_oracle_error(self):
        sch = _netlist("schematic", "board", [{"name": "VCC", "pins": [{"ref": "U1", "num": "1"}]}])
        bad_net = b"[{\"schematic\":\"board\",\"nets\":\"not-a-list\"}]"
        store = {_sha(sch): sch, _sha(bad_net): bad_net, "0" * 64: b"wrong-bytes"}
        checker = named_connectivity_checker(store.__getitem__)

        self.assertEqual(
            checker(self.binding, b"{}", {"checker_id": EDA_NAMED_CONNECTIVITY, "checker_version": "1", "inputs": {}})["verdict"],
            "unavailable",
        )
        self.assertEqual(
            checker(self.binding, b"{}", self._contract("bad", _sha(sch), "false"))["verdict"],
            "unavailable",
        )
        self.assertEqual(
            checker(self.binding, b"{}", self._contract(_sha(sch), _sha(sch), "maybe"))["verdict"],
            "unavailable",
        )
        # Missing artifact -> KeyError -> unavailable
        self.assertEqual(
            checker(self.binding, b"{}", self._contract(_sha(sch), "f" * 64, "false"))["verdict"],
            "unavailable",
        )
        # Digest mismatch -> unavailable
        self.assertEqual(
            checker(self.binding, b"{}", self._contract("0" * 64, _sha(sch), "false"))["verdict"],
            "unavailable",
        )
        # Malformed netlist -> compare_observations raises -> unavailable
        self.assertEqual(
            checker(self.binding, b"{}", self._contract(_sha(bad_net), _sha(sch), "false"))["verdict"],
            "unavailable",
        )
        # Unsupported version or non-dict inputs -> unavailable
        self.assertEqual(
            checker(self.binding, b"{}", {"checker_id": EDA_NAMED_CONNECTIVITY, "checker_version": "2", "inputs": {}})["verdict"],
            "unavailable",
        )
        self.assertEqual(
            checker(self.binding, b"{}", {"checker_id": EDA_NAMED_CONNECTIVITY, "checker_version": "1", "inputs": []})["verdict"],
            "unavailable",
        )
