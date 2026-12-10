import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from m6eda.runtime import execute
from m6eda.evidence import fingerprint

class RuntimeTests(unittest.TestCase):
    def test_demo(self):
        r=execute("config/runtime-demo.json","examples/synthetic-demo.json","review")
        self.assertEqual(r["verification"],"synthetic-only")
        self.assertEqual(r["config_sha256"],fingerprint(r["config"]))
        self.assertEqual(r["result"]["policy_sha256"],fingerprint(r["policy"]))
        self.assertTrue(r["result"]["events"][0]["ok"])
    def test_no_fallback(self):
        with TemporaryDirectory() as d:
            p=Path(d)
            c=json.loads(Path("config/runtime-demo.json").read_text())
            c["provider"]="openai"
            (p/"runtime.json").write_text(json.dumps(c))
            (p/"review-only.json").write_text(Path("config/review-only.json").read_text())
            with self.assertRaisesRegex(ValueError,"no fallback"):
                execute(p/"runtime.json","examples/synthetic-demo.json","review")
