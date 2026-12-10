"""Black-box contract for the OCR-first visual observer CLI."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class VisualObserverCLIContractTests(unittest.TestCase):
    def test_contract_mode_never_captures_or_runs_ocr(self):
        process = subprocess.run(
            [sys.executable, "-m", "mac_orchestrator.visual_observer", "--contract"],
            cwd=ROOT, capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(process.returncode, 0, process.stderr)
        result = json.loads(process.stdout)
        self.assertEqual(result["schema_version"], "1")
        self.assertEqual(result["status"], "not_detected")
        self.assertFalse(result["session_ref_verified"])
        self.assertFalse(result["prompt_submitted"])
        self.assertFalse(result["api_call_made"])
        self.assertFalse(result["ui_action_performed"])
        self.assertFalse(result["screenshot_persisted"])
        self.assertFalse(result["raw_ocr_returned"])


if __name__ == "__main__":
    unittest.main()
