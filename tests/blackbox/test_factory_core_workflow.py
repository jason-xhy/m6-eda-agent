"""Behavior of the shared loop with an ordinary software capability."""

import unittest
from unittest.mock import Mock

from factory_core.workflow import run_workflow


class FactoryCoreWorkflowTests(unittest.TestCase):
    def run_parser_workflow(self, provider, invoke, *, max_steps):
        return run_workflow(
            "Parse the sample", provider,
            capabilities=[{"name": "parse"}, {"name": "write"}],
            allowed_tools=["parse", "unregistered"],
            max_steps=max_steps, invoke=invoke,
            base_sha256="a" * 64, policy_sha256="b" * 64,
        )

    def test_registered_selected_tool_dispatches_and_returns_evidence(self):
        dispatch = Mock(return_value={"integer": 42})
        action = {"tool": "parse", "arguments": {"text": "42"}}
        provider = Mock(side_effect=[action, {"final": "Parsed"}])
        result = self.run_parser_workflow(provider, dispatch, max_steps=2)
        dispatch.assert_called_once_with("parse", {"text": "42"})
        self.assertEqual(result, {
            "status": "finished", "base_sha256": "a" * 64,
            "policy_sha256": "b" * 64, "model_text_unverified": "Parsed",
            "events": [{"action": action, "ok": True, "result": {"integer": 42}}],
        })
        self.assertEqual(provider.call_args_list[1].args,
                         ("Parse the sample", [{"name": "parse"}], result["events"]))

    def test_unselected_or_unregistered_tool_is_denied_and_budget_is_bounded(self):
        dispatch = Mock()
        provider = Mock(side_effect=[
            {"tool": "write", "arguments": {}},
            {"tool": "unregistered", "arguments": {}},
        ])
        result = self.run_parser_workflow(provider, dispatch, max_steps=2)
        self.assertEqual(result["status"], "step_limit")
        self.assertEqual([event["error"] for event in result["events"]],
                         ["tool denied by policy", "tool denied by policy"])
        self.assertEqual(provider.call_count, 2)
        dispatch.assert_not_called()
