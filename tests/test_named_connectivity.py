import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from m6eda.connectivity import compare_nets
from m6eda.named_connectivity import compare_observations


class NamedConnectivityTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.sch = root / "schematic.json"
        self.pcb = root / "board.json"

    def write(self, path, identity, assignments):
        path.write_text(json.dumps([{identity: path.stem, "nets": [
            {"name": name, "pins": [{"ref": "X1", "num": number}]}
            for number, name in assignments
        ]}]), encoding="utf-8")

    def test_names_sources_and_unobserved_endpoints(self):
        self.write(self.sch, "schematic", [("1", "IN"), ("2", "OUT"), ("3", "SCH_ONLY")])
        self.write(self.pcb, "pcb", [("1", "IN"), ("2", "ALT"), ("4", "PCB_ONLY")])
        original = [p.read_bytes() for p in (self.sch, self.pcb)]
        result = compare_observations(self.sch, self.pcb)
        self.assertEqual([row["verdict"] for row in result["endpoints"]],
                         ["match", "mismatch", "unobserved", "unobserved"])
        self.assertIsNone(result["endpoints"][2]["pcb_net"])
        self.assertIsNone(result["endpoints"][3]["sch_net"])
        for side, raw in zip(("schematic", "pcb"), original):
            self.assertEqual(result[f"{side}_source"]["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual([p.read_bytes() for p in (self.sch, self.pcb)], original)
        groups = [[['X1', '1']], [['X1', '2']]]
        self.assertEqual(compare_nets(groups, groups), {"missing_partitions": [], "extra_partitions": []})

    def test_rejects_malformed_or_ambiguous_assignments(self):
        self.write(self.pcb, "pcb", [("1", "IN")])
        for document, expected in (
            ([], "one observed design"),
            ([{"pcb": "X", "nets": []}], "schematic observation"),
            ([{"schematic": "X", "nets": {}}], "nets must be"),
        ):
            with self.subTest(expected=expected), self.assertRaisesRegex(ValueError, expected):
                self.sch.write_text(json.dumps(document), encoding="utf-8")
                compare_observations(self.sch, self.pcb)
        for assignments, expected in (
            ([("1", " ")], "named net"),
            ([("", "IN")], "physical pin"),
            ([("1", "IN"), ("1", "ALT")], "ambiguous"),
        ):
            with self.subTest(expected=expected), self.assertRaisesRegex(ValueError, expected):
                self.write(self.sch, "schematic", assignments)
                compare_observations(self.sch, self.pcb)

    def test_schematic_unconnected_rows_require_identity_and_preserve_named_assignments(self):
        self.write(self.sch, "schematic", [("1", "IN")])
        self.write(self.pcb, "pcb", [("1", "IN"), ("2", "OUT")])
        document = json.loads(self.sch.read_text())
        document[0]["unconnected"] = [
            {"ref": "X1", "num": "1"},
            {"ref": "X1", "num": "2"},
            {"ref": "X1"},
            {"ref": "", "num": "3"},
            {"ref": "X1", "num": 4},
            None,
        ]
        self.sch.write_text(json.dumps(document))
        result = compare_observations(self.sch, self.pcb)["endpoints"]
        self.assertEqual([(row["physical_number"], row["sch_net"], row["pcb_net"],
                           row["verdict"]) for row in result],
                         [("1", "IN", "IN", "match"), ("2", None, "OUT", "unobserved")])
        document[0]["unconnected"] = {"ref": "X1", "num": "3"}
        self.sch.write_text(json.dumps(document))
        self.assertEqual(compare_observations(self.sch, self.pcb)["endpoints"], result)
