"""Black-box contract for the OCR-first visual observer CLI."""
import json
import os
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
        self.assertEqual(result["schema_version"], "2")
        self.assertEqual(result["status"], "not_detected")
        self.assertFalse(result["session_ref_verified"])
        self.assertFalse(result["prompt_submitted"])
        self.assertFalse(result["api_call_made"])
        self.assertFalse(result["ui_action_performed"])
        self.assertFalse(result["screenshot_persisted"])
        self.assertFalse(result["raw_ocr_returned"])


    def test_unconfirmed_capture_is_refused(self):
        result = subprocess.run(
            [sys.executable, "-m", "mac_orchestrator.visual_observer"],
            cwd=ROOT, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(json.loads(result.stdout)["error_code"], "CAPTURE_CONFIRMATION_REQUIRED")

    def test_invalid_monitor_index_fails_before_mss_import(self):
        result = subprocess.run(
            [sys.executable, "-m", "mac_orchestrator.visual_observer",
             "--confirm-capture", "--monitor-index", "0"],
            cwd=ROOT, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "error")
        self.assertEqual(payload["error_code"], "INVALID_MONITOR_INDEX")
        self.assertFalse(payload["ui_action_performed"])

    def test_confirmed_ssh_is_refused(self):
        result = subprocess.run(
            [sys.executable, "-m", "mac_orchestrator.visual_observer", "--confirm-capture"],
            cwd=ROOT, env=dict(os.environ, SSH_TTY="fixture"),
            capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(json.loads(result.stdout)["error_code"], "LOCAL_GUI_REQUIRED")


if __name__ == "__main__":
    unittest.main()
