import unittest
import json
from tempfile import TemporaryDirectory
from factory.ledger import save_record

class LedgerTests(unittest.TestCase):
    def test_exclusive(self):
        with TemporaryDirectory() as d:
            p=save_record(d,"F001-run1",{"state":"built"})
            self.assertEqual(json.loads(p.read_text()),{"state":"built"})
            with self.assertRaises(FileExistsError):
                save_record(d,"F001-run1",{"state":"approved"})
    def test_traversal(self):
        with TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                save_record(d,"../escape",{})
