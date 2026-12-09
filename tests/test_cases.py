import unittest
from m6eda.cases import rehearse

class CasesTests(unittest.TestCase):
    def test_rehearsal(self):
        r=rehearse()
        self.assertEqual(r["verification"],"synthetic-only")
        self.assertEqual(len(r["cases"]),3)
        self.assertTrue(all(c["passed"] for c in r["cases"]))
