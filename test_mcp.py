import json
import pathlib
import sys
import tempfile
import textwrap
import unittest

import mcp

SERVER = textwrap.dedent("""
    import json, sys
    for line in sys.stdin:
        msg = json.loads(line)
        method = msg.get("method")
        if "id" not in msg:
            continue
        if method == "initialize":
            result = {"protocolVersion": "2024-11-05",
                      "serverInfo": {"name": "fake", "version": "1"}}
        elif method == "tools/list":
            result = {"tools": [{"name": "echo", "description": "Echo text",
                      "inputSchema": {"type": "object",
                      "properties": {"text": {"type": "string"}},
                      "required": ["text"]}}]}
        elif method == "tools/call":
            text = msg["params"]["arguments"].get("text", "")
            result = {"content": [{"type": "text", "text": "echo:" + text}]}
        else:
            print(json.dumps({"jsonrpc": "2.0", "id": msg["id"],
                  "error": {"code": -32601, "message": "nope"}}), flush=True)
            continue
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"],
              "result": result}), flush=True)
""")

HANG = "import time; time.sleep(60)\n"


class McpTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.server = pathlib.Path(self.dir.name) / "server.py"
        self.server.write_text(SERVER)
        self.cfg = {"command": sys.executable, "args": [str(self.server)]}

    def test_config_roundtrip_and_validation(self):
        config = mcp.McpConfig(pathlib.Path(self.dir.name))
        config.add("fake", self.cfg)
        again = mcp.McpConfig(pathlib.Path(self.dir.name))
        self.assertIn("fake", again.servers)
        with self.assertRaises(mcp.McpError):
            config.add("bad name!", self.cfg)
        with self.assertRaises(mcp.McpError):
            config.add("x", {"command": "echo hi; rm -rf /"})
        with self.assertRaises(mcp.McpError):
            config.add("x", {"command": "echo", "env": {"BAD-KEY": "v"}})

    def test_client_list_and_call(self):
        client = mcp.McpClient("fake", self.cfg, timeout=10)
        try:
            client.start()
            self.assertEqual([t["name"] for t in client.tools], ["echo"])
            self.assertEqual(client.call("echo", {"text": "hi"}), "echo:hi")
            with self.assertRaises(mcp.McpError):
                client.call("nope", {})
        finally:
            client.close()

    def test_manager_specs_and_call(self):
        config = mcp.McpConfig(pathlib.Path(self.dir.name))
        config.add("fake", self.cfg)
        manager = mcp.McpManager(config)
        try:
            specs = manager.refresh()
            self.assertEqual(specs[0]["function"]["name"], "mcp__fake__echo")
            self.assertTrue(manager.owns("mcp__fake__echo"))
            self.assertEqual(manager.call("mcp__fake__echo", {"text": "yo"}),
                             "echo:yo")
            self.assertIn("fake / echo",
                          manager.describe("mcp__fake__echo", {"text": "yo"}))
        finally:
            manager.close()

    def test_missing_command_and_timeout(self):
        with self.assertRaises(mcp.McpError):
            mcp.McpClient("x", {"command": "definitely-not-a-real-cmd-xyz"}).start()
        hang = pathlib.Path(self.dir.name) / "hang.py"
        hang.write_text(HANG)
        client = mcp.McpClient("hang", {"command": sys.executable,
                                        "args": [str(hang)]}, timeout=2)
        with self.assertRaises(mcp.McpError):
            client.start()

    def test_format_result(self):
        self.assertEqual(mcp.format_result(
            {"content": [{"type": "text", "text": "a"},
                         {"type": "image", "data": "..."}]}),
            "a\n[image content omitted]")
        self.assertTrue(mcp.format_result(
            {"isError": True, "content": [{"type": "text", "text": "bad"}]}
        ).startswith("Tool error:"))


if __name__ == "__main__":
    unittest.main()
