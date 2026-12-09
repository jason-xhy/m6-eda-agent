import unittest
from m6eda.snapshot import snapshot, compare, summarize_web_probe

class SnapshotTests(unittest.TestCase):
    def make(self, footprint="0603", coverage="complete", revision="demo-1"):
        return snapshot("synthetic", revision, coverage, {"schematic":[{"ref":"R1","footprint":footprint}],"pcb":[]})
    def test_equal(self):
        self.assertEqual(compare(self.make(),self.make())["schematic"],{"removed":[],"added":[]})
    def test_changed(self):
        self.assertEqual(compare(self.make(),self.make("0805"))["schematic"],{"removed":[("R1","0603")],"added":[("R1","0805")]})
    def test_partial(self):
        with self.assertRaises(ValueError):
            compare(self.make(coverage="partial"),self.make())
    def test_revision(self):
        with self.assertRaises(ValueError):
            compare(self.make(),self.make(revision="demo-2"))
    def test_probe(self):
        p={"schema":"m6-web-probe-v1","results":{"schematic":{"ok":True,"count":1,"components":[{"ref":None}]},"pcb":{"ok":False}}}
        s=summarize_web_probe(p)
        self.assertEqual(s["coverage"],"partial")
        self.assertEqual(s["results"]["schematic"]["refs"],[None])
        self.assertFalse(s["results"]["pcb"]["available"])
    def test_count(self):
        p={"schema":"m6-web-probe-v1","results":{"schematic":{"ok":True,"count":2,"components":[]},"pcb":{"ok":False}}}
        with self.assertRaises(ValueError):
            summarize_web_probe(p)
