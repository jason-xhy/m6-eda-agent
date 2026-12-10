import unittest
from m6eda.report import render

class ReportTests(unittest.TestCase):
    def test_escape(self):
        p={"schematic":[{"ref":"<script>alert(1)</script>","footprint":""}],"pcb":[]}
        s=render(p)
        self.assertNotIn("<script>",s)
        self.assertIn("&lt;script&gt;",s)
    def test_label(self):
        self.assertIn("not real EDA acceptance",render({"schematic":[],"pcb":[]}))
