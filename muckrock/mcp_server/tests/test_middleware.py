"""Tests for logging MCP tool calls"""

# Django
from django.test import SimpleTestCase

# Standard Library
import asyncio

# Third Party
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp_types import CallToolResult

# MuckRock
from muckrock.mcp_server.middleware import _is_error, log_tool_calls

LOGGER = "muckrock.mcp_server.middleware"

server = MCPServer("test", middleware=[log_tool_calls])


@server.tool()
def works() -> str:
    """Succeeds"""
    return "done"


@server.tool()
def refuses() -> str:
    """Raises an error meant for the user"""
    raise ToolError("Out of requests")


@server.tool()
def breaks() -> str:
    """Raises an unexpected exception"""
    raise ValueError("bug")


@server.tool()
def rejects() -> str:
    """Raises a protocol error"""
    raise MCPError(-32602, "bad params")


def connect():
    """An in-process client for the test server"""
    # astroid on Python 3.15 reads Client's KW_ONLY marker as a parameter
    return Client(server)  # pylint: disable=no-value-for-parameter


async def call(name):
    async with connect() as client:
        try:
            return await client.call_tool(name, {})
        except MCPError:
            return None


class LogToolCallsTests(SimpleTestCase):
    """Each tool call is logged once with its outcome"""

    def assert_logged(self, name, outcome):
        with self.assertLogs(LOGGER, "INFO") as logs:
            asyncio.run(call(name))
        assert len(logs.records) == 1, logs.output
        record = logs.records[0]
        assert record.tool == name
        assert record.outcome == outcome
        assert isinstance(record.elapsed, int)
        assert f"mcp tool {name} user=None " in record.getMessage()

    def test_a_successful_call_is_logged_as_ok(self):
        self.assert_logged("works", "ok")

    def test_a_tool_error_is_logged_as_error(self):
        self.assert_logged("refuses", "error")

    def test_an_unexpected_exception_is_logged_as_error(self):
        self.assert_logged("breaks", "error")

    def test_a_protocol_error_is_logged_as_exception(self):
        self.assert_logged("rejects", "exception")

    def test_listing_tools_is_not_logged(self):
        async def list_tools():
            async with connect() as client:
                await client.list_tools()

        with self.assertNoLogs(LOGGER, "INFO"):
            asyncio.run(list_tools())

    def test_an_error_result_model_counts_as_an_error(self):
        assert _is_error(CallToolResult(content=[], is_error=True))
        assert not _is_error(CallToolResult(content=[]))
