import unittest
from m6eda.config import load_config
from m6eda.policy import validate_policy
from m6eda.agent import run

class PolicyConfigTests(unittest.TestCase):
    def test_config(self):
        c,p=load_config("config/runtime-demo.json")
        self.assertEqual(c["provider"],"mock")
        self.assertNotIn("plan",p["allowed_tools"])
    def test_denial(self):
        _,p=load_config("config/runtime-demo.json")
        def provider(task,tools,events):
            self.assertNotIn("plan",[t["name"] for t in tools])
            return {"tool":"plan","arguments":{}}
        r=run({"schematic":[],"pcb":[]},"demo",provider,policy=p)
        self.assertEqual(len(r["events"]),5)
        self.assertTrue(all(not e["ok"] for e in r["events"]))
        self.assertIn("policy_sha256",r)
    def test_unknown(self):
        with self.assertRaises(ValueError):
            validate_policy({"schema":"m6-policy-v1","allowed_tools":["shell"],"max_steps":5})
    def test_limit(self):
        with self.assertRaises(ValueError):
            validate_policy({"schema":"m6-policy-v1","allowed_tools":[],"max_steps":21})
