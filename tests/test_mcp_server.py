import asyncio
import importlib.util
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from tests.d004_execution_fixture import ARGS, DOC, active_task


@unittest.skipUnless(importlib.util.find_spec("mcp"), "optional MCP SDK not installed")
class MCPServerTests(unittest.TestCase):
    def test_server_module_imports_and_main_binds_loopback(self):
        from mac_companion import mcp_server

        with patch.object(mcp_server.mcp, "run") as run:
            mcp_server.main([])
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
        from mac_companion.d004_execution import ExecutionGuard
        from mac_companion.d004_owner import D004AttemptOwner
        from mac_companion.d004_receipts import read_scope

        async def invoke(server, tool, arguments):
            async with Client(server, raise_exceptions=False) as client:
                return await client.call_tool(tool, arguments)

        with TemporaryDirectory() as temp:
            tasks = Path(temp) / "tasks.db"
            _, scope = active_task(tasks, limit=1)
            guard = ExecutionGuard(D004AttemptOwner(tasks, "FIXTURE-001", 1, clock=lambda: 1010))
            server = mcp_server.create_server(guard)
            tool = "companion.eda.doc_api"
            with patch.object(mcp_server, "companion_eda_doc_api", return_value=DOC) as call, \
                 patch.object(mcp_server, "companion_health") as health, \
                 patch.object(mcp_server, "companion_eda_invoke_help") as help_runner:
                for name, args in (
                    (tool, ARGS),
                    (tool, {"class_name": "invalid dotted value", "d004_scope": scope}),
                    (tool, dict(ARGS, d004_scope="0" * 64)),
                    ("companion.health", {"d004_scope": scope}),
                    ("companion.eda.invoke_help", {"d004_scope": scope}),
                ):
                    with self.subTest(name=name, args=args):
                        self.assertTrue(asyncio.run(invoke(server, name, args)).is_error)
                call.assert_not_called()
                health.assert_not_called()
                help_runner.assert_not_called()
                result = asyncio.run(invoke(server, tool, dict(ARGS, d004_scope=scope)))
                self.assertFalse(result.is_error)
                self.assertTrue(asyncio.run(invoke(server, tool, dict(ARGS, d004_scope=scope))).is_error)
                self.assertTrue(asyncio.run(invoke(mcp_server.mcp, tool,
                                                   dict(ARGS, d004_scope=scope))).is_error)
                legacy = asyncio.run(invoke(mcp_server.mcp, tool, ARGS))
            self.assertEqual(call.call_count, 2)
            call.assert_called_with("Fixture", None)
            native = result.model_dump(by_alias=True)["structuredContent"]["d004_receipt"]
            self.assertEqual([native], read_scope(tasks, scope))
            self.assertEqual(json.loads(result.content[0].text)["d004_receipt"], native)
            self.assertIsNone(legacy.structured_content)
            self.assertNotIn("d004_receipt", json.loads(legacy.content[0].text))

    def test_partial_d004_startup_does_not_fall_back_to_ordinary_listener(self):
        from mac_companion import mcp_server

        with patch.object(mcp_server.mcp, "run") as run, patch("sys.stderr"):
            for args in (["--d004"], ["--task-id", "FIXTURE-001"]):
                with self.subTest(args=args), self.assertRaises(SystemExit):
                    mcp_server.main(args)
            with patch.dict("os.environ", {"M6_D004_RECEIPTS_DB": "/synthetic/legacy.db"}):
                with self.assertRaises(SystemExit):
                    mcp_server.main([])
        run.assert_not_called()

    def test_db_only_d004_startup_refuses_to_listen(self):
        from mac_companion import mcp_server

        with TemporaryDirectory() as temp:
            tasks = Path(temp) / "tasks.db"
            active_task(tasks)
            with patch.object(mcp_server, "create_server") as create, \
                 patch.object(mcp_server.mcp, "run") as run, patch("sys.stderr"), \
                 self.assertRaises(SystemExit):
                mcp_server.main(["--d004", "--supervisor-db", str(tasks),
                                 "--task-id", "FIXTURE-001", "--attempt", "1"])
            create.assert_not_called()
            run.assert_not_called()

    def test_d004_endpoint_failure_never_falls_back_to_local_tool(self):
        from mcp import Client
        from mac_companion import mcp_server
        from mac_companion.d004_codes import CALL_NOT_ADMITTED, OUTCOME_UNAVAILABLE

        endpoint = Mock()
        server = mcp_server.create_server(execute_d004=endpoint)
        scope = "a" * 64

        async def check():
            async with Client(server, raise_exceptions=False) as client:
                tools = await client.list_tools()
                self.assertEqual({tool.name for tool in tools.tools},
                                 {"companion.health", "companion.eda.doc_api"})
                missing = await client.call_tool("companion.health", {})
                self.assertTrue(missing.is_error)
                self.assertEqual(missing.content[0].text, CALL_NOT_ADMITTED)
                endpoint.assert_not_called()
                for failure in (None, OSError("private endpoint failure detail")):
                    endpoint.reset_mock()
                    endpoint.side_effect = failure
                    endpoint.return_value = {"status": "healthy"}
                    result = await client.call_tool("companion.health", {"d004_scope": scope})
                    self.assertTrue(result.is_error)
                    self.assertEqual(result.content[0].text, OUTCOME_UNAVAILABLE)
                    endpoint.assert_called_once_with(scope, "companion.health", {})

        with patch.object(mcp_server, "companion_health") as local:
            asyncio.run(check())
        local.assert_not_called()

    def test_supplied_endpoint_requires_explicit_d004_mode(self):
        from mac_companion import mcp_server

        with patch.object(mcp_server.MCPServer, "run") as run, patch("sys.stderr"):
            with self.assertRaises(SystemExit):
                mcp_server.main([], execute_d004=Mock())
            with self.assertRaises(SystemExit):
                mcp_server.main(["--d004"], execute_d004="untrusted configuration value")
        run.assert_not_called()
