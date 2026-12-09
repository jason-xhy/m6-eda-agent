import unittest
from m6eda.connectivity import compare_nets

class ConnectivityTests(unittest.TestCase):
    def test_order(self):
        a=[[["R1","1"],["C1","2"]],[["R1","2"]]]
        b=[[["R1","2"]],[["C1","2"],["R1","1"]]]
        self.assertEqual(compare_nets(a,b),{"missing_partitions":[],"extra_partitions":[]})
    def test_split(self):
        r=compare_nets([[["R1","1"],["C1","2"]]],[[["R1","1"]],[["C1","2"]]])
        self.assertEqual(len(r["missing_partitions"]),1)
        self.assertEqual(len(r["extra_partitions"]),2)
    def test_duplicate(self):
        with self.assertRaises(ValueError):
            compare_nets([[["R1","1"]],[["R1","1"]]],[])
    def test_invalid(self):
        with self.assertRaises(ValueError):
            compare_nets([[["R1",""]]],[])
