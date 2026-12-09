import unittest
from m6eda.backup import capture, restore

class BackupTests(unittest.TestCase):
    def test_restore(self):
        original=b'{"demo":1}'
        self.assertEqual(restore(capture(original)),original)
    def test_corrupt(self):
        r=capture(b"original")
        r["data"]=b"changed"
        with self.assertRaises(ValueError):
            restore(r)
    def test_scope(self):
        r=capture(b"demo")
        r["scope"]="real"
        with self.assertRaises(ValueError):
            restore(r)
