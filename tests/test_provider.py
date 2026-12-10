import unittest
from types import SimpleNamespace as N
from m6eda.provider import make_provider
from m6eda.agent import TOOLS

class ProviderTests(unittest.TestCase):
    def provider(self,message):
        def create(**kwargs):
            self.assertEqual(kwargs["model"],"test-model")
            self.assertFalse(kwargs["parallel_tool_calls"])
            return N(choices=[N(message=message)])
        return make_provider(N(chat=N(completions=N(create=create))),"test-model")
    def test_final(self):
        self.assertEqual(self.provider(N(tool_calls=[],content="done"))("task",TOOLS,[]),{"final":"done"})
    def test_call(self):
        c=N(type="function",function=N(name="audit",arguments="{}"))
        self.assertEqual(self.provider(N(tool_calls=[c],content=None))("task",TOOLS,[]),{"tool":"audit","arguments":{}})
    def test_multiple(self):
        with self.assertRaises(ValueError):
            self.provider(N(tool_calls=[1,2],content=None))("task",TOOLS,[])
    def test_bad_args(self):
        c=N(type="function",function=N(name="audit",arguments="[]"))
        with self.assertRaises(ValueError):
            self.provider(N(tool_calls=[c],content=None))("task",TOOLS,[])
