"""Blackbox end-to-end test for governed F003 acceptance with m6eda.named_connectivity."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from m6eda.named_connectivity import compare_observations
from m6eda.semantic_checker import (
    EDA_NAMED_CONNECTIVITY,
    EDA_NAMED_CONNECTIVITY_VERSION,
    named_connectivity_checker,
)
from mac_companion import supervisor as s
from mac_companion.ci_evidence import Policy
from mac_companion.evaluator_attestation import generate_keypair
from tests.governance_fixture import RULES_SHA256, arch_report, attest
from tests.test_mac_companion_iteration_gate import reports


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


class EdaSemanticGateBlackboxTests(unittest.TestCase):
    def test_governed_f003_rejects_mismatch_and_forged_report_and_accepts_match(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "supervisor.sqlite3"
            priv, pub = generate_keypair()
            s.configure_governance_policy(
                db, project_id="m6eda-proj", rules_sha256=RULES_SHA256,
                evaluators={"key-1": ("evaluator-a", pub.hex())},
            )
            s.configure_ci_policy(db, project_id="m6eda-proj", policy=Policy("example/factory", 41, "b" * 40))
            s.configure_semantic_checkers(
                db, project_id="m6eda-proj",
                checkers={EDA_NAMED_CONNECTIVITY: EDA_NAMED_CONNECTIVITY_VERSION},
            )

            sch_ok = json.dumps([{"schematic": "b1", "nets": [{"name": "VCC", "pins": [{"ref": "U1", "num": "1"}]}]}]).encode()
            pcb_ok = json.dumps([{"pcb": "b1", "nets": [{"name": "VCC", "pins": [{"ref": "U1", "num": "1"}]}]}]).encode()
            pcb_bad = json.dumps([{"pcb": "b1", "nets": [{"name": "GND", "pins": [{"ref": "U1", "num": "1"}]}]}]).encode()

            sp = Path(td) / "sch.json"
            pp_ok = Path(td) / "pcb_ok.json"
            pp_bad = Path(td) / "pcb_bad.json"
            sp.write_bytes(sch_ok)
            pp_ok.write_bytes(pcb_ok)
            pp_bad.write_bytes(pcb_bad)

            body_ok = json.dumps(compare_observations(sp, pp_ok), sort_keys=True).encode("utf-8")
            body_bad = json.dumps(compare_observations(sp, pp_bad), sort_keys=True).encode("utf-8")
            artifacts = {_sha(sch_ok): sch_ok, _sha(pcb_ok): pcb_ok, _sha(pcb_bad): pcb_bad}
            checkers = {EDA_NAMED_CONNECTIVITY: named_connectivity_checker(artifacts.__getitem__)}

            # 1. Mismatch task is blocked
            s.create_task(
                db, task_id="EDA-MISMATCH", project_id="m6eda-proj", kind="validation",
                title="Mismatch", objective="check", acceptance_criteria=["ok"],
                payload={
                    "semantic_contract": {
                        "checker_id": EDA_NAMED_CONNECTIVITY,
                        "checker_version": EDA_NAMED_CONNECTIVITY_VERSION,
                        "inputs": {
                            "schematic_sha256": _sha(sch_ok),
                            "pcb_sha256": _sha(pcb_bad),
                            "allow_unobserved": "false",
                        },
                    }
                },
                now=100,
            )
            s.claim_next(db, builder_id="builder-a", workspace_id="wt-b", now=101)
            ba = reports(attempt=1)
            ba["architecture_review"] = arch_report("builder", "builder-a", "wt-b", "EDA-MISMATCH", 1, "a" * 40)
            ba["actual_tool_result"] = {
                "project_id": "m6eda-proj", "task_id": "EDA-MISMATCH", "attempt": 1,
                "candidate": "a" * 40, "result_sha256": _sha(body_bad),
            }
            s.submit_for_evaluation(db, task_id="EDA-MISMATCH", builder_id="builder-a", evidence=ba, now=102)
            for rid, role in ((301, "builder"), (302, "evaluator")):
                with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval", attempt=1)):
                    s.verify_iteration_ci(db, task_id="EDA-MISMATCH", attempt=1, role=role, run_id=rid, now=103)
            ea = reports(role="eval", attempt=1)
            ea["architecture_review"] = arch_report("evaluator", "evaluator-a", "wt-e", "EDA-MISMATCH", 1, "a" * 40)
            ea["actual_tool_result"] = dict(ba["actual_tool_result"])
            att_bad = attest(
                priv, "key-1", project_id="m6eda-proj", task_id="EDA-MISMATCH", attempt=1,
                candidate_commit="a" * 40, evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-e", verdict="passed", evidence=ea,
            )
            with self.assertRaisesRegex(s.SupervisorError, "semantic mismatch"):
                s.evaluate_task(
                    db, task_id="EDA-MISMATCH", evaluator_id="evaluator-a",
                    evaluator_workspace_id="wt-e", verdict="passed", evidence=ea,
                    now=104, attestation=att_bad,
                    trusted_result_reader=lambda _: body_bad,
                    semantic_checkers=checkers,
                )

            # 2. True matching task passes after forged report is rejected
            s.create_task(
                db, task_id="EDA-MATCH", project_id="m6eda-proj", kind="validation",
                title="Match", objective="check", acceptance_criteria=["ok"],
                payload={
                    "semantic_contract": {
                        "checker_id": EDA_NAMED_CONNECTIVITY,
                        "checker_version": EDA_NAMED_CONNECTIVITY_VERSION,
                        "inputs": {
                            "schematic_sha256": _sha(sch_ok),
                            "pcb_sha256": _sha(pcb_ok),
                            "allow_unobserved": "false",
                        },
                    }
                },
                now=110,
            )
            s.claim_next(db, builder_id="builder-a", workspace_id="wt-b", now=111)
            bm = reports(attempt=1)
            bm["architecture_review"] = arch_report("builder", "builder-a", "wt-b", "EDA-MATCH", 1, "a" * 40)
            bm["actual_tool_result"] = {
                "project_id": "m6eda-proj", "task_id": "EDA-MATCH", "attempt": 1,
                "candidate": "a" * 40, "result_sha256": _sha(body_ok),
            }
            s.submit_for_evaluation(db, task_id="EDA-MATCH", builder_id="builder-a", evidence=bm, now=112)
            for rid, role in ((303, "builder"), (304, "evaluator")):
                with patch.object(s, "verify_run", return_value=reports(role="builder" if role == "builder" else "eval", attempt=1)):
                    s.verify_iteration_ci(db, task_id="EDA-MATCH", attempt=1, role=role, run_id=rid, now=113)
            em = reports(role="eval", attempt=1)
            em["architecture_review"] = arch_report("evaluator", "evaluator-a", "wt-e", "EDA-MATCH", 1, "a" * 40)
            em["actual_tool_result"] = dict(bm["actual_tool_result"])
            att_ok = attest(
                priv, "key-1", project_id="m6eda-proj", task_id="EDA-MATCH", attempt=1,
                candidate_commit="a" * 40, evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-e", verdict="passed", evidence=em,
            )
            done = s.evaluate_task(
                db, task_id="EDA-MATCH", evaluator_id="evaluator-a",
                evaluator_workspace_id="wt-e", verdict="passed", evidence=em,
                now=114, attestation=att_ok,
                trusted_result_reader=lambda _: body_ok,
                semantic_checkers=checkers,
            )
            self.assertEqual(done["status"], "completed")
