import json
import subprocess
import sys
import unittest

class CLITests(unittest.TestCase):
    def run_cli(self,*args):
        return subprocess.run([sys.executable,"-m","m6eda",*args],capture_output=True,text=True)
    def test_audit(self):
        p=self.run_cli("audit","examples/synthetic-demo.json")
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual({x["rule"] for x in json.loads(p.stdout)["findings"]},{"missing_field","missing_on_pcb","missing_on_schematic"})
    def test_plan(self):
        p=self.run_cli("plan","examples/synthetic-demo.json","--side","schematic","--ref","R1","--footprint","0805")
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertFalse(json.loads(p.stdout)["execution_supported"])
    def test_missing_file(self):
        p=self.run_cli("audit","examples/nonexistent.json")
        self.assertEqual(p.returncode,2)
    def test_missing_args(self):
        p=self.run_cli("plan","examples/synthetic-demo.json")
        self.assertEqual(p.returncode,2)
