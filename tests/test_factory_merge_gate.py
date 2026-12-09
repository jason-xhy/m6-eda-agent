import unittest
from factory.merge_gate import check_merge

class MergeGateTests(unittest.TestCase):
    def setUp(self):
        a,b,c="a"*40,"b"*40,"c"*40
        self.state={"state":"eligible_for_merge","candidate":a}
        self.args=dict(current_head=a,current_base=b,reviewed_base=b,merge_commit=c,merge_parents=[b,a],combined_ci={"head_sha":c,"status":"completed","conclusion":"success"})
    def test_success(self):
        self.assertEqual(check_merge(self.state,**self.args)["status"],"merge_candidate_checked")
    def test_stale_base(self):
        self.args["current_base"]="d"*40
        with self.assertRaises(ValueError):
            check_merge(self.state,**self.args)
    def test_wrong_parents(self):
        self.args["merge_parents"].reverse()
        with self.assertRaises(ValueError):
            check_merge(self.state,**self.args)
    def test_old_ci(self):
        self.args["combined_ci"]["head_sha"]="a"*40
        with self.assertRaises(ValueError):
            check_merge(self.state,**self.args)
