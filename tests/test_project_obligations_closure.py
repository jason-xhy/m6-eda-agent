"""Repository-local full-tree normative doc coverage and obligation closure tests."""
import json
import re
import subprocess
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]

UNFINISHED_PATTERNS = (
    re.compile(r"待实现"),
    re.compile(r"尚未实现"),
    re.compile(r"仍为计划目标"),
    re.compile(r"均未完成"),
    re.compile(r"以上均为计划，不代表已完成"),
    re.compile(r"Status:\s*architecture and requirements contract only", re.I),
)


def _is_normative_doc(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    base = norm.rsplit("/", 1)[-1]
    if base.startswith("README") or base.startswith("ROADMAP") or base == "AGENTS.md":
        return True
    if norm.startswith("docs/") and norm.endswith(".md"):
        return True
    if norm.startswith("skills/") and base == "SKILL.md":
        return True
    return False


class ProjectObligationsClosureTests(unittest.TestCase):
    def test_all_tracked_normative_docs_covered_and_delivery_docs_accurate(self):
        ledger_path = ROOT / "docs/project-obligations.json"
        self.assertTrue(ledger_path.is_file(), "missing docs/project-obligations.json")
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))

        tracked = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files"],
            capture_output=True, text=True, check=True,
        ).stdout.splitlines()
        norm_docs = {p for p in tracked if _is_normative_doc(p)}
        covered = set(ledger.get("covered_documents") or [])
        for ob in ledger.get("obligations") or []:
            covered.update(ob.get("source_docs") or [])
        self.assertEqual(norm_docs - covered, set(), f"unmapped normative docs: {sorted(norm_docs - covered)}")

        for ob in ledger.get("obligations") or []:
            self.assertIn(ob["status"], ("verified", "hard_blocked"), ob["id"])
            if ob["status"] == "verified":
                refs = ob.get("code_paths", []) + ob.get("test_paths", []) + ob.get("evidence_paths", [])
                self.assertTrue(refs, ob["id"])
                for rel in refs:
                    self.assertTrue((ROOT / rel).exists(), f"{ob['id']} missing {rel}")
            else:
                if "prohibition_anchor" in ob:
                    anchor = ob["prohibition_anchor"]
                    self.assertTrue((ROOT / anchor["path"]).exists(), f"{ob['id']} missing {anchor['path']}")
                    self.assertTrue(anchor.get("quote"), ob["id"])
                else:
                    ref_file = ob["prohibition_ref"].split("#", 1)[0]
                    self.assertTrue((ROOT / ref_file).exists(), f"{ob['id']} missing {ref_file}")

        for rel in ("README.md", "ROADMAP.md", "docs/acceptance.md", "skills/m6-eda-agent/SKILL.md", "docs/f006-observability.md"):
            text = (ROOT / rel).read_text(encoding="utf-8")
            for pat in UNFINISHED_PATTERNS:
                self.assertIsNone(pat.search(text), f"{rel} matched stale unfinished pattern {pat.pattern!r}")


if __name__ == "__main__":
    unittest.main()
