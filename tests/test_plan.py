import unittest
from copy import deepcopy
from m6eda.plan import propose_footprint, digest

class PlanTests(unittest.TestCase):
    def setUp(self):
        self.p={"schematic":[{"ref":"R1","footprint":"0603"}],"pcb":[]}
    def test_review_only(self):
        old=deepcopy(self.p)
        plan=propose_footprint(self.p,"schematic","R1","0805")
        self.assertEqual(self.p,old)
        self.assertEqual(plan["status"],"pending_human_review")
        self.assertFalse(plan["execution_supported"])
        self.assertEqual(plan["base_sha256"],digest(old))
    def test_missing(self):
        with self.assertRaises(ValueError):
            propose_footprint(self.p,"pcb","R1","0805")
    def test_duplicate(self):
        self.p["schematic"]*=2
        with self.assertRaises(ValueError):
            propose_footprint(self.p,"schematic","R1","0805")
    def test_blank(self):
        with self.assertRaises(ValueError):
            propose_footprint(self.p,"schematic","R1"," ")
