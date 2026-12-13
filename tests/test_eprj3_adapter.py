import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path

from m6eda.capabilities import eprj3_tools
from m6eda.cli_provider import make_cli_provider, validate_single_action
from m6eda.config import load_config
from m6eda.eprj3 import (
    audit_eprj3,
    check_eprj3_consistency,
    load_eprj3_project,
    parse_record_stream,
    project_manifest_sha256,
)
from m6eda.eprj3_revision import apply_eprj3_revision, propose_eprj3_revision
from m6eda.lceda_cli import (
    default_lceda_binary,
    inspect_eprj3_headless,
    query_mode,
    validate_eprj3_format,
)
from m6eda.runtime import run_eprj3_agent

REPO_ROOT = Path(__file__).resolve().parent.parent
CASE1 = REPO_ROOT / "examples/eprj3/case1_component_audit"
CASE2 = REPO_ROOT / "examples/eprj3/case2_sch_pcb_consistency"
CASE3 = REPO_ROOT / "examples/eprj3/case3_controlled_revision"


def _write_mock_lceda(tmpdir: Path, *, mode: str = "OFFLINE", validate_error: int = 0, fail_invoke: bool = False) -> Path:
    script = tmpdir / "mock_lceda.py"
    log_file = tmpdir / "lceda_calls.log"
    script.write_text(
        f"""#!{sys.executable}
import json, sys
from pathlib import Path

args = sys.argv[1:]
with open({str(log_file)!r}, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\\n")

if args[:2] == ["mode", "query"]:
    print(json.dumps({{"ok": True, "mode": {mode!r}}}))
elif args[:2] == ["format", "validate"]:
    err = {validate_error}
    print(json.dumps({{"ok": err == 0, "summary": {{"error": err, "warning": 0}}}}))
elif args and args[0] == "open":
    print(json.dumps({{"ok": True, "headless": True, "sessionId": "sess-mock-1"}}))
elif args and args[0] == "invoke":
    if {fail_invoke!r}:
        print("boom", file=sys.stderr)
        sys.exit(1)
    print(json.dumps({{"ok": True, "data": {{"offline": True, "schCount": 2, "pcbCount": 2, "nets": ["FACTORY_IN"]}}}}))
elif args[:2] == ["session", "close"]:
    print(json.dumps({{"ok": True, "closed": True}}))
else:
    sys.exit(2)
""",
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return script


class Eprj3ReaderAndAuditTests(unittest.TestCase):
    def test_manifest_sha256_determinism_and_security(self):
        h1 = project_manifest_sha256(CASE1)
        h2 = project_manifest_sha256(CASE1)
        self.assertEqual(h1, h2)
        self.assertEqual(len(h1), 64)

        with self.assertRaises(ValueError):
            project_manifest_sha256(CASE1 / "nonexistent")

        with tempfile.TemporaryDirectory() as td:
            outside = Path(td) / "secret.txt"
            outside.write_text("secret", encoding="utf-8")
            proj = Path(td) / "proj"
            shutil.copytree(CASE3, proj)
            (proj / "escape").symlink_to(outside)
            with self.assertRaises(ValueError):
                project_manifest_sha256(proj)

    def test_load_rejects_bom_crlf_and_malformed_records(self):
        with self.assertRaises(ValueError):
            parse_record_stream("")
        with self.assertRaises(ValueError):
            parse_record_stream('{"type":"DOCHEAD"}||{}\r\n')
        with self.assertRaises(ValueError):
            parse_record_stream('{"type":"DOCHEAD"}||{}')
        with self.assertRaises(ValueError):
            parse_record_stream("badline\n")
        with self.assertRaises(ValueError):
            parse_record_stream("{badjson}||{}\n")
        with self.assertRaises(ValueError):
            parse_record_stream('{"no_type":1}||{}\n')
        with self.assertRaises(ValueError):
            parse_record_stream('{"type":"META"}||{bad}\n')
        with self.assertRaises(ValueError):
            parse_record_stream('{"type":"META"}||{}\n')

        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "proj"
            shutil.copytree(CASE3, proj)
            sch_file = proj / "sch/Case3SCH/Main.esch2"
            sch_file.write_bytes(b"\xef\xbb\xbf" + sch_file.read_bytes())
            with self.assertRaisesRegex(ValueError, "BOM"):
                load_eprj3_project(proj)

    def test_case1_audit_findings(self):
        res = audit_eprj3(CASE1)
        rules = {f["rule"] for f in res["findings"]}
        self.assertEqual(
            rules,
            {"invalid_value_format", "missing_value", "missing_on_pcb", "footprint_mismatch_sch_pcb"},
        )

    def test_case2_consistency_and_unobserved(self):
        res = check_eprj3_consistency(CASE2)
        self.assertEqual(res["status"], "inconsistent")
        self.assertEqual(res["missing_on_schematic"], ["R4"])
        self.assertEqual(len(res["footprint_mismatch"]), 1)
        self.assertEqual(res["footprint_mismatch"][0]["ref"], "R2")
        self.assertEqual(len(res["unobserved_schematic_pins"]), 4)
        self.assertEqual(res["pin_pad_net_mismatch"], [])

    def test_pin_net_mismatch_and_duplicate_ref(self):
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "proj"
            shutil.copytree(CASE3, proj)
            sch_file = proj / "sch/Case3SCH/Main.esch2"
            extra_pin_net = '{"type":"PIN_NET","ticket":999,"id":"pn1"}||{"componentId":"de98e36a819c6afa","pinNumber":"1","netName":"WRONG_NET"}|\n'
            sch_file.write_text(sch_file.read_text(encoding="utf-8") + extra_pin_net, encoding="utf-8")
            cons = check_eprj3_consistency(proj)
            self.assertEqual(cons["status"], "inconsistent")
            self.assertEqual(len(cons["pin_pad_net_mismatch"]), 1)
            self.assertEqual(cons["pin_pad_net_mismatch"][0]["schematic_net"], "WRONG_NET")


class Eprj3RevisionTests(unittest.TestCase):
    def test_propose_apply_and_rollback(self):
        spec = json.loads((CASE3 / "revision_spec.json").read_text(encoding="utf-8"))
        plan = propose_eprj3_revision(CASE3, spec["operations"])
        self.assertEqual(plan["status"], "pending_approval")
        self.assertTrue(plan["typed_plan"]["fail_closed"])

        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "out_proj"
            # Wrong approval token
            with self.assertRaises(ValueError):
                apply_eprj3_revision(CASE3, target, plan, approval_token="APPROVE:bad")
            # Same source/target
            with self.assertRaises(ValueError):
                apply_eprj3_revision(CASE3, CASE3, plan, approval_token=f"APPROVE:{plan['plan_sha256']}")

            # Simulated failure -> atomic rollback
            rb = apply_eprj3_revision(
                CASE3,
                target,
                plan,
                approval_token=f"APPROVE:{plan['plan_sha256']}",
                simulate_failure=True,
            )
            self.assertEqual(rb["status"], "rolled_back")
            self.assertEqual(rb["result_sha256"], plan["base_sha256"])
            self.assertEqual(project_manifest_sha256(CASE3), plan["base_sha256"])

            # Successful apply
            ok = apply_eprj3_revision(
                CASE3,
                target,
                plan,
                approval_token=f"APPROVE:{plan['plan_sha256']}",
            )
            self.assertEqual(ok["status"], "applied")
            self.assertNotEqual(ok["result_sha256"], plan["base_sha256"])
            self.assertEqual(project_manifest_sha256(CASE3), plan["base_sha256"])
            loaded = load_eprj3_project(target)
            r1_sch = next(c for c in loaded["schematic"] if c["ref"] == "R1")
            r1_pcb = next(c for c in loaded["pcb"] if c["ref"] == "R1")
            self.assertEqual(r1_sch["value"], "22k")
            self.assertEqual(r1_pcb["value"], "22k")
            self.assertEqual(next(p for p in r1_pcb["pads"] if p["number"] == "1")["net"], "FACTORY_OUT")

    def test_footprint_revision_and_duplicate_target_rejection(self):
        with self.assertRaises(ValueError):
            propose_eprj3_revision(
                CASE3,
                [
                    {"op": "set_component_footprint", "side": "schematic", "ref": "R1", "footprint": "A"},
                    {"op": "set_component_footprint", "side": "schematic", "ref": "R1", "footprint": "B"},
                ],
            )
        plan = propose_eprj3_revision(
            CASE3,
            [
                {"op": "set_component_footprint", "side": "schematic", "ref": "R2", "footprint": "NewPads"},
                {"op": "set_component_footprint", "side": "pcb", "ref": "R2", "footprint": "NewPads"},
            ],
        )
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "fp_out"
            res = apply_eprj3_revision(CASE3, target, plan, approval_token=f"APPROVE:{plan['plan_sha256']}")
            self.assertEqual(res["status"], "applied")
            loaded = load_eprj3_project(target)
            self.assertEqual(next(c for c in loaded["schematic"] if c["ref"] == "R2")["footprint"], "NewPads")
            self.assertEqual(next(c for c in loaded["pcb"] if c["ref"] == "R2")["footprint"], "NewPads")


class LcedaCliAndProviderTests(unittest.TestCase):
    def test_default_binary_and_mock_lceda_wrapper(self):
        self.assertIn("LCEDA-Pro", default_lceda_binary())
        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            mock_bin = _write_mock_lceda(tdp, mode="HALF_OFFLINE", validate_error=0)
            self.assertEqual(query_mode(str(mock_bin)), "HALF_OFFLINE")
            v = validate_eprj3_format(CASE3, binary=str(mock_bin))
            self.assertTrue(v["ok"])
            insp = inspect_eprj3_headless(CASE3, binary=str(mock_bin))
            self.assertTrue(insp["headless"])
            self.assertEqual(insp["session_id"], "sess-mock-1")
            calls = (tdp / "lceda_calls.log").read_text(encoding="utf-8")
            self.assertIn('["session", "close", "--session", "sess-mock-1", "--destroy", "true"]', calls)
            self.assertIn('["session", "abort", "--session", "sess-mock-1"]', calls)

            # Verify session close runs even when invoke fails
            fail_bin = _write_mock_lceda(tdp / "fail" if False else tdp, mode="OFFLINE", fail_invoke=True)
            (tdp / "lceda_calls.log").unlink()
            with self.assertRaises(RuntimeError):
                inspect_eprj3_headless(CASE3, binary=str(fail_bin))
            calls_after = (tdp / "lceda_calls.log").read_text(encoding="utf-8")
            self.assertIn('["session", "close", "--session", "sess-mock-1", "--destroy", "true"]', calls_after)

            # Verify ONLINE mode is rejected
            online_bin = _write_mock_lceda(tdp, mode="ONLINE")
            with self.assertRaises(ValueError):
                query_mode(str(online_bin))

    def test_cli_provider_scrubs_openai_key_and_runs_workflow(self):
        validate_single_action({"final": "done"})
        validate_single_action({"tool": "eprj3_audit", "arguments": {}})
        for bad in (123, {"final": 1}, {"tool": "", "arguments": {}}, {"tool": "x", "arguments": []}, {"tool": "x", "arguments": {}, "extra": 1}):
            with self.assertRaises(ValueError):
                validate_single_action(bad)
        with self.assertRaises(ValueError):
            make_cli_provider("unknown-provider")
        with self.assertRaises(ValueError):
            make_cli_provider("stdio-json")
        self.assertTrue(callable(make_cli_provider("claude-cli", model="sonnet")))
        self.assertTrue(callable(make_cli_provider("codex-cli", model="gpt-5")))
        self.assertTrue(callable(make_cli_provider("agy-cli", model="auto")))
        self.assertTrue(callable(make_cli_provider("gemini-cli", model="gemini-2.5-pro")))

        with tempfile.TemporaryDirectory() as td:
            prov_script = Path(td) / "prov.py"
            prov_script.write_text(
                f"""#!{sys.executable}
import json, os, sys
assert "OPENAI_API_KEY" not in os.environ
req = json.loads(sys.stdin.read())
if not req["prior_tool_events"]:
    print(json.dumps({{"tool": "eprj3_audit", "arguments": {{}}}}))
else:
    print(json.dumps({{"result": json.dumps({{"final": "audited"}})}}))
""",
                encoding="utf-8",
            )
            prov_script.chmod(prov_script.stat().st_mode | stat.S_IXUSR)
            old_key = os.environ.get("OPENAI_API_KEY")
            os.environ["OPENAI_API_KEY"] = "sk-" + "secret-must-be-scrubbed"
            try:
                res = run_eprj3_agent(
                    CASE1,
                    "audit case1",
                    provider_name="stdio-json",
                    command=[str(prov_script)],
                )
            finally:
                if old_key is None:
                    os.environ.pop("OPENAI_API_KEY", None)
                else:
                    os.environ["OPENAI_API_KEY"] = old_key
            self.assertEqual(res["result"]["status"], "finished")
            self.assertEqual(res["result"]["model_text_unverified"], "audited")
            self.assertTrue(res["result"]["events"][0]["ok"])

        mock_res = run_eprj3_agent(CASE2, "check consistency", provider_name="mock")
        self.assertEqual(mock_res["result"]["status"], "finished")
        self.assertGreaterEqual(len(mock_res["result"]["events"]), 2)

        bundle = eprj3_tools(CASE3)
        with self.assertRaises(ValueError):
            bundle["invoke"]("unknown_tool", {})

        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "cfg.json"
            pol = Path(td) / "review-only.json"
            pol.write_text((REPO_ROOT / "config/review-only.json").read_text(encoding="utf-8"), encoding="utf-8")
            cfg.write_text(
                json.dumps({
                    "schema": "m6-config-v1",
                    "provider": "claude-cli",
                    "model": "sonnet",
                    "adapter": "cli",
                    "policy": "review-only",
                }),
                encoding="utf-8",
            )
            loaded_cfg, _ = load_config(cfg)
            self.assertEqual(loaded_cfg["provider"], "claude-cli")

    def test_record_contest_demo_scenes_and_path_sanitization(self):
        from scripts.record_contest_demo import build_demo_scenes, collect_live_demo_evidence

        ev = collect_live_demo_evidence(REPO_ROOT, include_lceda=False)
        self.assertEqual(ev["case1_rc"], 0)
        self.assertEqual(ev["case2_rc"], 0)
        self.assertEqual(ev["case3_plan_rc"], 0)
        self.assertEqual(ev["case3_rollback"]["status"], "rolled_back")
        self.assertEqual(ev["case3_applied"]["status"], "applied")
        scenes = build_demo_scenes(ev)
        self.assertEqual(len(scenes), 6)
        combined = "\n".join(html_src for _, _, html_src in scenes)
        self.assertIn("#嘉立创EDA AI生态热身赛", combined)
        self.assertNotIn("/Us" + "ers/", combined)
        self.assertNotIn("/var/folders/", combined)


if __name__ == "__main__":
    unittest.main()
