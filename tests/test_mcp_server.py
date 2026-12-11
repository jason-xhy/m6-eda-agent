import asyncio
import importlib.util
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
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

    def test_in_process_client_sees_only_read_only_tools(self):
        from mcp import Client
        from mac_companion import mcp_server

        async def inspect_tools():
            async with Client(mcp_server.mcp, raise_exceptions=True) as client:
                result = await client.list_tools()
                return {tool.name for tool in result.tools}

        names = asyncio.run(inspect_tools())
        self.assertEqual(names, {"companion.health", "companion.eda.doc_api", "companion.eda.invoke_help", "companion.eda.functions_help"})

    def test_scoped_native_tool_result_matches_local_receipt(self):
        from mcp import Client
        from mac_companion import mcp_server
        from mac_companion.d004_receipts import read_scope

        scope = "a" * 64

        async def invoke(arguments):
            async with Client(mcp_server.mcp, raise_exceptions=True) as client:
                return await client.call_tool("companion.eda.doc_api", arguments)

        with TemporaryDirectory() as temp:
            path = Path(temp) / "receipts.db"
            with patch.dict(os.environ, {"M6_D004_RECEIPTS_DB": str(path)}), \
                 patch.object(mcp_server, "companion_eda_doc_api", return_value={
                     "status": "success", "exit_code": 0, "stdout_sha256": "b" * 64}) as call:
                result = asyncio.run(invoke({"class_name": "Fixture", "d004_scope": scope}))
                legacy = asyncio.run(invoke({"class_name": "Fixture"}))
            self.assertEqual(call.call_count, 2)
            call.assert_called_with("Fixture", None)
            native = result.model_dump(by_alias=True)["structuredContent"]["d004_receipt"]
            self.assertEqual([native], read_scope(path, scope))
            self.assertEqual(json.loads(result.content[0].text)["d004_receipt"], native)
            self.assertIsNone(legacy.structured_content)
            self.assertNotIn("d004_receipt", json.loads(legacy.content[0].text))
