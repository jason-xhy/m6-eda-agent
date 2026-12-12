import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class NamedConnectivityCliTests(unittest.TestCase):
    def test_reads_two_netlists_and_reports_an_observed_change(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sch = root / "sch.json"
            pcb = root / "pcb.json"
            args = [sys.executable, "-B", "-m", "m6eda", "compare-named-nets", str(sch)]

            def write(path, side, second_net):
                path.write_text(json.dumps([{side: "Factory", "nets": [
                    {"name": name, "pins": [{"ref": "X1", "num": str(number)}]}
                    for number, name in enumerate(("TEST_IN", second_net), start=1)
                ]}]), encoding="utf-8")

            write(sch, "schematic", "TEST_OUT")
            for net, verdicts in (("TEST_ALT", ["match", "mismatch"]),
                                  ("TEST_OUT", ["match", "match"])):
                write(pcb, "pcb", net)
                before = sch.read_bytes(), pcb.read_bytes()
                actual = json.loads(subprocess.check_output([*args, "--pcb-netlist", str(pcb)]))
                self.assertEqual([row["physical_number"] for row in actual["endpoints"]], ["1", "2"])
                self.assertEqual([row["verdict"] for row in actual["endpoints"]], verdicts)
                self.assertEqual(actual["endpoints"][1]["pcb_net"], net)
                self.assertEqual((sch.read_bytes(), pcb.read_bytes()), before)
            missing = subprocess.run(args, capture_output=True, text=True, check=False)
            self.assertEqual(missing.returncode, 2)
            self.assertIn("--pcb-netlist", missing.stderr)
