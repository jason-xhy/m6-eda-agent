import unittest
from copy import deepcopy
from m6eda.plan import propose_footprint
from m6eda.simulate import simulate

class SimulationTests(unittest.TestCase):
    def setUp(self):
        self.p={"schematic":[{"ref":"R1","footprint":"0603"}],"pcb":[]}
        self.plan=propose_footprint(self.p,"schematic","R1","0805")
    def test_copy(self):
        old=deepcopy(self.p)
        result=simulate(self.p,self.plan)
        self.assertEqual(self.p,old)
        self.assertEqual(result["project"]["schematic"][0]["footprint"],"0805")
        self.assertNotEqual(result["before_sha256"],result["after_sha256"])
    def test_stale(self):
        self.p["schematic"][0]["footprint"]="0402"
        with self.assertRaises(ValueError):
            simulate(self.p,self.plan)
    def test_tampered(self):
        self.plan["change"]["before"]="0402"
        with self.assertRaises(ValueError):
            simulate(self.p,self.plan)
