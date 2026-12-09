import unittest
from factory.review_packet import packet

class ReviewPacketTests(unittest.TestCase):
    def test_packet(self):
        r=packet("F001","a"*40,"b"*40,b"spec")
        self.assertEqual(r["status"],"awaiting_independent_review")
        self.assertEqual(len(r["spec_sha256"]),64)
    def test_same(self):
        with self.assertRaises(ValueError):
            packet("F001","a"*40,"a"*40,b"spec")
