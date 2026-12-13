import json
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
CASE1 = REPO_ROOT / "examples/eprj3/case1_component_audit"
CASE2 = REPO_ROOT / "examples/eprj3/case2_sch_pcb_consistency"
CASE3 = REPO_ROOT / "examples/eprj3/case3_controlled_revision"


class Eprj3BlackboxCLITests(unittest.TestCase):
    def run_cli(self, *args: str):
        return subprocess.run(
            [sys.executable, "-m", "m6eda", *args],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )

    def test_audit_and_consistency_cli(self):
        p1 = self.run_cli("audit-eprj3", str(CASE1))
        self.assertEqual(p1.returncode, 0, p1.stderr)
        d1 = json.loads(p1.stdout)
        self.assertEqual(d1["schema"], "m6-eprj3-audit-v1")
        self.assertIn("invalid_value_format", {f["rule"] for f in d1["findings"]})

        p2 = self.run_cli("check-consistency-eprj3", str(CASE2))
        self.assertEqual(p2.returncode, 0, p2.stderr)
        d2 = json.loads(p2.stdout)
        self.assertEqual(d2["status"], "inconsistent")
        self.assertEqual(d2["missing_on_schematic"], ["R4"])

    def test_plan_and_apply_revision_cli(self):
        p_plan = self.run_cli(
            "plan-revision-eprj3",
            str(CASE3),
            "--operations",
            str(CASE3 / "revision_spec.json"),
        )
        self.assertEqual(p_plan.returncode, 0, p_plan.stderr)
        plan = json.loads(p_plan.stdout)
        self.assertEqual(plan["status"], "pending_approval")

        with tempfile.TemporaryDirectory() as td:
            plan_path = Path(td) / "plan.json"
            plan_path.write_text(p_plan.stdout, encoding="utf-8")
            target_dir = Path(td) / "revised_case3"

            p_rb = self.run_cli(
                "apply-revision-eprj3",
                str(CASE3),
                "--target-dir",
                str(target_dir),
                "--plan",
                str(plan_path),
                "--approval-token",
                f"APPROVE:{plan['plan_sha256']}",
                "--simulate-failure",
            )
            self.assertEqual(p_rb.returncode, 0, p_rb.stderr)
            self.assertEqual(json.loads(p_rb.stdout)["status"], "rolled_back")

            p_ok = self.run_cli(
                "apply-revision-eprj3",
                str(CASE3),
                "--target-dir",
                str(target_dir),
                "--plan",
                str(plan_path),
                "--approval-token",
                f"APPROVE:{plan['plan_sha256']}",
            )
            self.assertEqual(p_ok.returncode, 0, p_ok.stderr)
            self.assertEqual(json.loads(p_ok.stdout)["status"], "applied")

    def test_lceda_inspect_and_agent_run_cli(self):
        with tempfile.TemporaryDirectory() as td:
            mock_bin = Path(td) / "mock_lceda.py"
            mock_bin.write_text(
                f"""#!{sys.executable}
import json, sys
args = sys.argv[1:]
if args[:2] == ["mode", "query"]:
    print(json.dumps({{"ok": True, "mode": "OFFLINE"}}))
elif args[:2] == ["format", "validate"]:
    print(json.dumps({{"ok": True, "summary": {{"error": 0, "warning": 0}}}}))
elif args and args[0] == "open":
    print(json.dumps({{"ok": True, "headless": True, "sessionId": "s-bb-1"}}))
elif args and args[0] == "invoke":
    print(json.dumps({{"ok": True, "data": {{"offline": True}}}}))
elif args[:2] == ["session", "close"]:
    print(json.dumps({{"ok": True}}))
""",
                encoding="utf-8",
            )
            mock_bin.chmod(mock_bin.stat().st_mode | stat.S_IXUSR)

            pv = self.run_cli("lceda-inspect", str(CASE3), "--validate-only", "--binary", str(mock_bin))
            self.assertEqual(pv.returncode, 0, pv.stderr)
            self.assertTrue(json.loads(pv.stdout)["ok"])

            pi = self.run_cli("lceda-inspect", str(CASE3), "--binary", str(mock_bin))
            self.assertEqual(pi.returncode, 0, pi.stderr)
            self.assertTrue(json.loads(pi.stdout)["headless"])

        pa = self.run_cli("agent-run", str(CASE1), "--provider", "mock", "--task", "audit")
        self.assertEqual(pa.returncode, 0, pa.stderr)
        self.assertEqual(json.loads(pa.stdout)["result"]["status"], "finished")

        perr = self.run_cli("agent-run", str(CASE1))
        self.assertEqual(perr.returncode, 2)

        pdemo = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/record_contest_demo.py"), "--skip-lceda", "--dry-run", "--output", str(CASE1 / "unused.mp4")],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(pdemo.returncode, 0, pdemo.stderr)
        demo_meta = json.loads(pdemo.stdout)
        self.assertTrue(demo_meta["dry_run"])
        self.assertEqual(len(demo_meta["scenes"]), 6)


if __name__ == "__main__":
    unittest.main()
