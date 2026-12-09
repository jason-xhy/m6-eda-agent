import importlib.util
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional MCP SDK not installed")
class MCPServerTests(unittest.TestCase):
    def test_server_module_imports_and_main_binds_loopback(self):
        from mac_companion import mcp_server

        with patch.object(mcp_server.mcp, "run") as run:
            mcp_server.main()
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["transport"], "streamable-http")
        self.assertEqual(kwargs["host"], "127.0.0.1")
        self.assertEqual(kwargs["port"], 8765)
        self.assertTrue(kwargs["stateless_http"])
        self.assertEqual(kwargs["streamable_http_path"], "/mcp")
