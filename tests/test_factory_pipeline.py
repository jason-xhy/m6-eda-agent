import unittest
from factory.pipeline import prepare,finalize,spec_hash

class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.sha="a"*40
        self.state=prepare("F001",b"spec","builder",self.sha,["factory/gate.py"],["governance"])
        self.args=dict(reviewer="reviewer",reviewed_candidate=self.sha,reviewed_spec=spec_hash(b"spec"),passed=True,evidence="log",approver="approver",ci_run={"id":1,"head_sha":self.sha,"status":"completed","conclusion":"success","event":"pull_request","workflow_id":2,"repository":{"full_name":"owner/repo"}},repository="owner/repo",workflow_id=2,human_approved=True)
    def test_success(self):
        self.assertEqual(finalize(self.state,**self.args)["state"],"eligible_for_merge")
    def test_bad_ci(self):
        self.args["ci_run"]["head_sha"]="b"*40
        with self.assertRaises(ValueError):
            finalize(self.state,**self.args)
    def test_changed_spec(self):
        self.args["reviewed_spec"]=spec_hash(b"changed")
        with self.assertRaises(ValueError):
            finalize(self.state,**self.args)
    def test_rejected(self):
        self.args["passed"]=False
        self.assertEqual(finalize(self.state,**self.args)["state"],"rejected")
    def test_wrong_layers(self):
        with self.assertRaises(ValueError):
            prepare("F001",b"spec","builder",self.sha,["factory/gate.py"],["data"])
