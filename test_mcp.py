import json
import pathlib
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import Mock, patch

import mcp
from version import __version__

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

    def test_injection_environment_is_case_insensitive(self):
        for key in ("Path", "SYSTEMRoot", "comspec", "Pathext", "ld_preload", "LD_LIBRARY_PATH",
                    "DyLd_Insert_Libraries", "DYLD_FRAMEWORK_PATH", "PythonPath", "PYTHONHOME",
                    "node_options", "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "RUBYOPT", "PERL5OPT",
                    "BASH_ENV", "PSModulePath", "PHPRC", "NODE_PATH", "JDK_JAVA_OPTIONS",
                    "https_proxy", "ALL_PROXY", "Git_Exec_Path", "GIT_EXTERNAL_DIFF",
                    "__PYVENV_LAUNCHER__", "K" * 129):
            with self.subTest(key=key), self.assertRaises(mcp.McpError):
                mcp.validate_server("server", dict(self.cfg, env={key: "value"}))
        mcp.validate_server("server", dict(self.cfg, env={"API_TOKEN": "allowed"}))

    def test_inline_code_rejected_but_script_paths_allowed(self):
        for flag in ("-IX", "-IW"):
            with self.subTest(flag=flag), self.assertRaises(mcp.McpError):
                mcp.validate_server("server", {"command": "python",
                                               "args": [flag, "server.py", "-c", "1"]})
        for command, flag in (("python", "-c"), ("PYTHON3.EXE", "-cprint(1)"),
                              ("python3.12", "-Ic"), ("py", "-c"), ("node", "-e"),
                              ("node.exe", "--eval=1"), ("node", "-p"), ("deno", "eval"),
                              ("bun", "--eval"), ("ruby", "-e1"), ("perl", "-pe"),
                              ("php", "-r"), ("pwsh", "-Command"), ("powershell", "-enc")):
            with self.subTest(command=command, flag=flag), self.assertRaises(mcp.McpError):
                mcp.validate_server("server", {"command": command, "args": [flag, "1"]})
        self.assertEqual(mcp.validate_server("server", self.cfg)["args"], [str(self.server)])
        mcp.validate_server("server", {"command": "python", "args": ["-m", "server", "--config", "file"]})
        mcp.validate_server("server", {"command": "python", "args": ["server.py", "-c", "file"]})

    def test_approval_masks_secrets_and_resolves_executable(self):
        args = ["server.py", "--token", "value1", "--API-KEY=value2", "--secret", "value3",
                "password=value4", "Authorization: Bearer value5", "Bearer", "value6",
                "sk-1234567890abcdefgh", "--key", "value7", "--port", "8888"]
        cfg = {"command": "python", "args": args, "cwd": self.dir.name,
               "env": {"API_TOKEN": "value8"}}
        with patch.object(mcp.shutil, "which", return_value=sys.executable):
            review = mcp.McpClient("fake", cfg).review()
        data = json.loads(review.split("\n", 1)[1])
        self.assertEqual(data["command"], str(pathlib.Path(sys.executable).resolve()))
        self.assertEqual(data["script"], str(self.server.resolve()))
        self.assertEqual(data["environment keys"], ["API_TOKEN"])
        self.assertIn("server.py", data["args"])
        self.assertIn("8888", data["args"])
        self.assertIn("[redacted]", review)
        self.assertNotIn("sk-1234567890abcdefgh", review)
        for i in range(1, 9):
            self.assertNotIn("value" + str(i), review)
        self.assertEqual(cfg["args"][2], "value1")

    def test_start_requires_review_and_same_executable(self):
        client = mcp.McpClient("fake", self.cfg)
        with patch.object(mcp.subprocess, "Popen") as launch:
            with self.assertRaises(mcp.McpError):
                client.start()
            client.review()
            with patch.object(mcp, "_resolve_command", return_value=str(self.server)), \
                    self.assertRaises(mcp.McpError):
                client.start()
            client.review()
            client.cfg["args"].append("changed")
            with self.assertRaises(mcp.McpError):
                client.start()
            client.review()
            self.server.write_text("# changed after review")
            with self.assertRaises(mcp.McpError):
                client.start()
            launch.assert_not_called()

    def test_start_rejects_changed_directory_or_environment(self):
        for key, value in (("cwd", self.dir.name), ("env", {"API_TOKEN": "changed"})):
            client = mcp.McpClient("fake", self.cfg)
            client.review()
            client.cfg[key] = value
            with self.subTest(key=key), patch.object(mcp.subprocess, "Popen") as launch:
                with self.assertRaises(mcp.McpError):
                    client.start()
                launch.assert_not_called()

    def test_discovery_cannot_add_or_change_approved_servers(self):
        config = mcp.McpConfig(self.dir.name)
        config.add("first", self.cfg)
        manager = mcp.McpManager(config)
        reviewed, text = manager.review()
        self.assertIn("first", text)
        config.add("second", self.cfg)
        config.add("first", dict(self.cfg, env={"API_TOKEN": "changed"}))
        with patch.object(mcp.McpClient, "start") as start:
            self.assertEqual(manager.refresh(reviewed), [])
            start.assert_not_called()
        self.assertIn("first", manager.errors)

    def test_start_isolates_process_group_and_close_terminates_it(self):
        client = mcp.McpClient("fake", self.cfg)
        client.review()
        # Popen is mocked, so proc._handle is a Mock whose int() is 1:
        # handing that to AssignProcessToJobObject fails Win32 6
        # (invalid handle) and the fail-closed start refuses. Mock
        # the job layer instead and assert its lifecycle; the real
        # assignment is covered by the live-server tests below. The
        # CREATE_SUSPENDED resume layer needs the same treatment:
        # proc.pid is a Mock, so no real thread ever matches it and
        # the fail-closed resume refuses the start on Windows.
        job_handle = 0x1234 if mcp.os.name == "nt" else None
        kernel = Mock()
        with patch.object(mcp.subprocess, "Popen") as launch, patch.object(
            client, "_request", return_value={"protocolVersion": mcp.PROTOCOL}
        ), patch.object(client, "_notify"), patch.object(client, "_list_tools", return_value=[]), \
                patch.object(mcp, "_apply_job_limits",
                             return_value=job_handle) as apply_job, \
                patch.object(mcp, "_resume_suspended",
                             return_value=True) as resume, \
                patch.object(mcp, "_configure_job_api",
                             return_value=kernel), \
                patch.object(mcp, "_kill_tree") as kill:
            client.start()
            apply_job.assert_called_once_with(launch.return_value)
            if mcp.os.name == "nt":
                resume.assert_called_once_with(launch.return_value)
            else:
                resume.assert_not_called()
            options = launch.call_args.kwargs
            self.assertEqual(client._request.call_args.args[1]["clientInfo"]["version"], __version__)
            if mcp.os.name == "nt":
                self.assertTrue(options["creationflags"] & mcp.subprocess.CREATE_NEW_PROCESS_GROUP)
                self.assertTrue(options["creationflags"] & mcp.CREATE_SUSPENDED)
            else:
                self.assertTrue(options["start_new_session"])
            reaper = client.close()
            client.close()
            if reaper is not None:
                reaper.join(2)
            kill.assert_called_once_with(launch.return_value)
            if job_handle is not None:
                kernel.CloseHandle.assert_called_once_with(job_handle)

    def test_tree_termination_and_fallback(self):
        proc = Mock(pid=1234)
        with patch.object(mcp.os, "name", "posix"), patch.object(
            mcp.os, "killpg", create=True
        ) as killpg, patch.object(mcp.signal, "SIGKILL", 9, create=True):
            mcp._kill_tree(proc)
            killpg.assert_called_once_with(1234, 9)
        with patch.object(mcp.os, "name", "nt"), patch.object(mcp.subprocess, "run") as run:
            mcp._kill_tree(proc)
            args = run.call_args.args[0]
            self.assertTrue(args[0].lower().endswith("taskkill.exe"))
            self.assertEqual(args[1:], ["/PID", "1234", "/T", "/F"])
            proc.kill.assert_not_called()
            run.side_effect = OSError
            mcp._kill_tree(proc)
            proc.kill.assert_called_once()

    def test_client_list_and_call(self):
        client = mcp.McpClient("fake", self.cfg, timeout=10)
        try:
            client.review()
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
            reviewed, _ = manager.review()
            specs = manager.refresh(reviewed)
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
            mcp.McpClient("x", {"command": "definitely-not-a-real-cmd-xyz"}).review()
        hang = pathlib.Path(self.dir.name) / "hang.py"
        hang.write_text(HANG)
        client = mcp.McpClient("hang", {"command": sys.executable,
                                        "args": [str(hang)]}, timeout=2)
        client.review()
        with self.assertRaises(mcp.McpError):
            client.start()

    def test_secrets_redacted_before_result_limit(self):
        cfg = dict(self.cfg, args=[str(self.server), "--token", "alpha", "--key=bravo"],
                   env={"API_TOKEN": "charlie"})
        client = mcp.McpClient("fake", cfg)
        client.proc = Mock()
        client.tools = [{"name": "echo"}]
        for value in ("alpha", "bravo", "charlie"):
            body = "x" * (mcp.MAX_RESULT - 4) + value
            result = {"content": [{"type": "text", "text": body}]}
            with self.subTest(value=value), patch.object(client, "_request", return_value=result):
                self.assertNotIn(value[:4], client.call("echo", {}))

    def test_notification_bytes_bounded_per_request(self):
        client = mcp.McpClient("fake", self.cfg)
        client.proc = Mock()
        client.cancel = None
        client.proc.stdout.readline.side_effect = [b"{}" + b" " * 60 + b"\n"] * 5 + [
            b'{"jsonrpc":"2.0","id":1,"result":{}}\n']
        with patch.object(mcp, "MAX_LINE", 64), patch.object(client, "close"), \
                self.assertRaises(mcp.McpError):
            client._request("test", {})

    def test_lolbins_blocked(self):
        for command in ("rundll32", "regsvr32.exe", "msiexec", "wmic",
                        "certutil", "schtasks", "installutil"):
            with self.subTest(command=command), self.assertRaises(mcp.McpError):
                mcp.validate_server("server", {"command": command,
                                               "args": ["x"]})

    def test_launch_warnings_for_runners_remote_and_preload(self):
        self.assertTrue(any("download" in w for w in
                            mcp._launch_warnings("/usr/bin/npx", ["-y", "pkg"])))
        self.assertTrue(any("remote URL" in w for w in mcp._launch_warnings(
            "/usr/bin/deno", ["run", "https://example.com/server.ts"])))
        self.assertTrue(any("Preload" in w for w in mcp._launch_warnings(
            "/usr/bin/node", ["-r", "evil.js", "server.js"])))
        self.assertTrue(any("module" in w for w in mcp._launch_warnings(
            sys.executable, ["-m", "server"])))
        self.assertEqual(mcp._launch_warnings(
            sys.executable, [str(self.server)]), [])

    def test_review_readable_unicode_and_bidi_escaped(self):
        folder = pathlib.Path(self.dir.name) / "服务器 目录"
        folder.mkdir()
        script = folder / "server.py"
        script.write_text(SERVER)
        cfg = {"command": sys.executable,
               "args": [str(script), "arg\u202eevil"]}
        review = mcp.McpClient("fake", cfg).review()
        self.assertIn("服务器 目录", review)  # not \uXXXX soup
        self.assertNotIn("\u202e", review)
        self.assertIn("\\u202e", review)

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
