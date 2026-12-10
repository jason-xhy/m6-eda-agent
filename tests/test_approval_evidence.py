import unittest
from m6eda.approval import record_decision, approved_simulation
from m6eda.plan import propose_footprint
from m6eda.evidence import rehearsal_record, verify, compare_rehearsals

class ApprovalEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.p={"schematic":[{"ref":"R1","footprint":"0603"}],"pcb":[]}
        self.plan=propose_footprint(self.p,"schematic","R1","0805")
    def test_approved(self):
        d=record_decision(self.plan,"test reviewer",True)
        self.assertEqual(approved_simulation(self.p,self.plan,d)["project"]["schematic"][0]["footprint"],"0805")
    def test_denied(self):
        with self.assertRaises(ValueError):
            approved_simulation(self.p,self.plan,record_decision(self.plan,"test reviewer",False))
    def test_changed(self):
        d=record_decision(self.plan,"test reviewer",True)
        self.plan["change"]["after"]="0402"
        with self.assertRaises(ValueError):
            approved_simulation(self.p,self.plan,d)
    def test_stale(self):
        d=record_decision(self.plan,"test reviewer",True)
        self.p["schematic"][0]["footprint"]="0402"
        with self.assertRaises(ValueError):
            approved_simulation(self.p,self.plan,d)
    def test_evidence(self):
        a=rehearsal_record("component","demo1",True)
        self.assertTrue(verify(a))
        a["body"]["passed"]=False
        self.assertFalse(verify(a))
    def test_compare(self):
        a=rehearsal_record("component","demo1",True)
        b=rehearsal_record("component","demo1",False)
        self.assertFalse(compare_rehearsals(a,b)["same_result"])
        with self.assertRaises(ValueError):
            compare_rehearsals(a,rehearsal_record("component","demo2",True))
