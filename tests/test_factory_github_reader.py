import unittest
import json
from io import BytesIO
from unittest.mock import patch
from factory.github_reader import read_evidence

class ReaderTests(unittest.TestCase):
    def test_read(self):
        pr={"state":"open","head":{"sha":"a"*40},"base":{"sha":"b"*40,"repo":{"full_name":"owner/repo"}}}
        run={"id":3,"head_sha":"a"*40,"status":"completed","conclusion":"success","event":"pull_request","workflow_id":2,"repository":{"full_name":"owner/repo"},"pull_requests":[{"number":1}]}
        with patch("factory.github_reader.urlopen",side_effect=[BytesIO(json.dumps(x).encode()) for x in (pr,run,pr)]):
            self.assertEqual(read_evidence("owner/repo",1,3,2)["base"],"b"*40)
    def test_invalid(self):
        with self.assertRaises(ValueError):
            read_evidence("../repo?x",1,3,2)
