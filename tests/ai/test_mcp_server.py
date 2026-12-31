"""An MCP client starts the server as a child process and talks to it over stdio."""
import asyncio
import json
import sys
import unittest
from pathlib import Path

from mcp import Client, StdioServerParameters

import support


def call(root, *calls):
    """Return the tool list and one result per (name, arguments) pair."""
    async def session():
        command = StdioServerParameters(command=sys.executable, args=["-X", "utf8", str(Path(__file__).with_name("mcp_fixture.py")), str(root)])
        async with Client(command, read_timeout_seconds=60) as client:
            return (await client.list_tools()).tools, [await client.call_tool(name, arguments) for name, arguments in calls]
    return asyncio.run(session())


class McpServerTests(support.ServiceProject, unittest.TestCase):
    def test_tools_over_stdio(self):
        tools, (found, counts, analysis, bad) = call(
            self.root, ("search_reviews", {"query": "pin tụt nhanh", "limit": 3}), ("aspect_statistics", {"aspect": "BATTERY"}),
            ("analyze_review", {"text": "pin tụt nhanh nhưng camera chụp nét"}), ("aspect_statistics", {"aspect": "DROP TABLE"}))
        self.assertEqual({t.name for t in tools}, {"search_reviews", "aspect_statistics", "analyze_review"})
        self.assertTrue(all(t.annotations.read_only_hint for t in tools))
        found, counts, analysis = (json.loads(r.content[0].text) for r in [found, counts, analysis])
        self.assertEqual((len(found["reviews"]), found["filter"]["sentiment"]), (3, "Negative"))
        self.assertEqual(counts["aspects"], self.service.statistics(["BATTERY"])["aspects"])
        self.assertEqual({a["aspect"]: a["sentiment"] for a in analysis["aspects"]}, {"BATTERY": "Negative", "CAMERA": "Positive"})
        self.assertTrue(bad.is_error)


if __name__ == "__main__":
    unittest.main()
