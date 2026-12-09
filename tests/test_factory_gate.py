import unittest
from factory.gate import start,built,evaluated,approved

class FactoryTests(unittest.TestCase):
    def setUp(self):
        self.sha="a"*40
        self.s=built(start("F001","spec","builder"),"builder",self.sha)
    def test_self_review(self):
        with self.assertRaises(ValueError):
            evaluated(self.s,"builder",self.sha,"spec",True,"log")
    def test_stale(self):
        with self.assertRaises(ValueError):
            evaluated(self.s,"reviewer","b"*40,"spec",True,"log")
    def test_spec(self):
        with self.assertRaises(ValueError):
            evaluated(self.s,"reviewer",self.sha,"changed",True,"log")
    def test_approval(self):
        s=evaluated(self.s,"reviewer",self.sha,"spec",True,"log")
        for actor,ci,human in [("reviewer",True,True),("approver",False,True),("approver",True,False)]:
            with self.assertRaises(ValueError):
                approved(s,actor,self.sha,ci,human)
        self.assertEqual(approved(s,"approver",self.sha,True,True)["state"],"eligible_for_merge")
    def test_rejected(self):
        s=evaluated(self.s,"reviewer",self.sha,"spec",False,"log")
        with self.assertRaises(ValueError):
            approved(s,"approver",self.sha,True,True)
