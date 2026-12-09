import unittest
from factory.change_gate import check_changes
from factory.ci_evidence import check_run

class FactoryEvidenceTests(unittest.TestCase):
    def test_layers(self):
        r=check_changes(["config/runtime-demo.json","m6eda/policy.py"],["configuration","policy"])
        self.assertTrue(r["human_review_required"])
    def test_undeclared(self):
        with self.assertRaises(ValueError):
            check_changes(["factory/gate.py"],["documentation"])
    def test_path(self):
        with self.assertRaises(ValueError):
            check_changes(["docs/../factory/gate.py"],["documentation"])
    def test_ci(self):
        r={"id":1,"head_sha":"a"*40,"status":"completed","conclusion":"success","event":"pull_request","workflow_id":2,"repository":{"full_name":"owner/repo"}}
        self.assertEqual(check_run(r,"owner/repo","a"*40,2)["run_id"],1)
        for key,value in [("head_sha","b"*40),("event","push"),("conclusion","failure"),("workflow_id",3)]:
            with self.subTest(key=key),self.assertRaises(ValueError):
                check_run(dict(r,**{key:value}),"owner/repo","a"*40,2)
