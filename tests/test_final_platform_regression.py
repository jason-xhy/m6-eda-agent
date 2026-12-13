"""Whitebox regression & documentation integrity tests for final project closeout."""
from __future__ import annotations

import hashlib
import re
import unittest
from pathlib import Path

from scripts.check_test_coverage import REQUIRED_TARGETS, TARGETS
from tests.test_two_pilot_invariants import FROZEN_CORE_SHA256

ROOT = Path(__file__).resolve().parents[1]


class FinalPlatformRegressionWhiteboxTests(unittest.TestCase):
    def test_frozen_core_unchanged_and_coverage_targets_preserved(self) -> None:
        actual = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((ROOT / "factory_core").glob("*.py"))
        }
        self.assertEqual(actual, FROZEN_CORE_SHA256)
        self.assertEqual(len(TARGETS), 31)
        self.assertEqual(len(REQUIRED_TARGETS), 19)

    def test_charter_and_final_delivery_docs_present_and_privacy_clean(self) -> None:
        charter = (ROOT / "docs" / "factory-core-charter.md").read_text(encoding="utf-8")
        delivery = (ROOT / "docs" / "final-delivery-index.md").read_text(encoding="utf-8")

        for section in (
            "## 1. Product definition",
            "## 2. Architecture layers",
            "## 3. Four-way separation",
            "## 4. Engineering workflow",
            "## 5. Self-improvement and updater trust",
            "## 6. Reliability requirements",
            "## 7. Project isolation",
            "## 8. Model and billing policy",
            "## 9. Current implementation reality",
            "## 10. Extraction roadmap",
            "## 11. Success criteria",
            "## 12. Testing quality gates",
        ):
            self.assertIn(section, charter)

        self.assertIn("`factory_core/`", delivery)
        self.assertIn("`factory_adapter/`", delivery)
        for digest in FROZEN_CORE_SHA256.values():
            self.assertIn(digest, delivery)

        forbidden_re = re.compile(
            "(" + "/U" + "sers/|/ho" + "me/|gh" + "p_|github_" + "pat_|BEGIN " + ".*PRIVATE KEY)"
        )
        for label, text in (("charter", charter), ("final-delivery-index", delivery)):
            self.assertNotRegex(text, forbidden_re, msg=label)
