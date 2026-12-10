import unittest
import sys
import subprocess
from m6eda.audit import audit
from m6eda.adapter import run_json

class Tests(unittest.TestCase):
    def test_clean(self):
        row={"ref":"R1","footprint":"0603"}
        self.assertEqual(audit({"schematic":[row],"pcb":[row]}),[])
    def test_duplicate(self):
        row={"ref":"R1","footprint":"0603"}
        self.assertIn("duplicate_ref",[x["rule"] for x in audit({"schematic":[row,row],"pcb":[row]})])
    def test_missing(self):
        self.assertEqual({x["rule"] for x in audit({"schematic":[{"ref":"R1","footprint":""}],"pcb":[]})},{"missing_field","missing_on_pcb"})
    def test_transport(self):
        self.assertEqual(run_json([sys.executable,"-c","print('{\\\"ok\\\": true}')"]),{"ok":True})
    def test_failure(self):
        with self.assertRaises(subprocess.CalledProcessError):
            run_json([sys.executable,"-c","raise SystemExit(3)"])
