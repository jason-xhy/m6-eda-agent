import unittest
from copy import deepcopy
from m6eda.agent import run, dispatch

class AgentTests(unittest.TestCase):
    def setUp(self):
        self.p={"schematic":[{"ref":"R1","footprint":"0603"}],"pcb":[]}
    def test_loop(self):
        def provider(task,tools,events):
            return {"final":"reviewed"} if events else {"tool":"audit","arguments":{}}
        r=run(self.p,"review",provider)
        self.assertEqual(r["status"],"finished")
        self.assertTrue(r["events"][0]["ok"])
        self.assertEqual(r["events"][0]["result"]["findings"][0]["rule"],"missing_on_pcb")
    def test_denied(self):
        r=run(self.p,"review",lambda *a:{"tool":"shell","arguments":{}},max_steps=1)
        self.assertEqual(r["status"],"step_limit")
        self.assertFalse(r["events"][0]["ok"])
    def test_plan_readonly(self):
        old=deepcopy(self.p)
        r=dispatch(self.p,"plan",{"side":"schematic","ref":"R1","footprint":"0805"})
        self.assertFalse(r["execution_supported"])
        self.assertEqual(self.p,old)
    def test_bad_args(self):
        with self.assertRaises(ValueError):
            dispatch(self.p,"audit",{"extra":True})
    def test_invalid_response(self):
        with self.assertRaises(ValueError):
            run(self.p,"review",lambda *a:None)
