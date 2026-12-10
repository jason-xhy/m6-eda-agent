import unittest
from m6eda.agent import dispatch

class AgentConnectivityTests(unittest.TestCase):
    def test_missing(self):
        with self.assertRaises(ValueError):
            dispatch({"schematic":[],"pcb":[]},"connectivity",{})
    def test_compare(self):
        p={"schematic":[],"pcb":[],"schematic_nets":[[["R1","1"]]],"pcb_nets":[]}
        r=dispatch(p,"connectivity",{})
        self.assertEqual(r["verification"],"normalized-partitions-only")
        self.assertEqual(len(r["differences"]["missing_partitions"]),1)
