import unittest
import subprocess
import sys
import json
from m6eda.audit import audit
from m6eda.adapter import run_json

class ValidationTests(unittest.TestCase):
    def test_invalid(self):
        for p in (None, {}, {"schematic":[{}],"pcb":[]}, {"schematic":[{"ref":1,"footprint":""}],"pcb":[]}):
            with self.subTest(p=p), self.assertRaises(ValueError):
                audit(p)
    def test_bad_json(self):
        with self.assertRaises(json.JSONDecodeError):
            run_json([sys.executable,"-c","print('bad')"])
    def test_timeout(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            run_json([sys.executable,"-c","import time; time.sleep(2)"],timeout=0.05)
    def test_bad_argv(self):
        for argv in ("echo", [], [1]):
            with self.assertRaises(ValueError):
                run_json(argv)
