"""MCP P0 hardening regressions: hash anchoring, runner forms, cwd, env."""
import hashlib
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

import mcp

SERVER = "import sys\nfor line in sys.stdin:\n    pass\n"


class HashAnchorTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.script = pathlib.Path(self.dir.name) / "server.py"
        self.script.write_bytes(SERVER.encode())
        self.cfg = {"command": sys.executable, "args": [str(self.script)]}

    def test_review_shows_command_and_script_sha256(self):
        review = mcp.McpClient("fake", self.cfg).review()
        data = json.loads(review.split("\n", 1)[1])
        self.assertEqual(
            data["script sha256"],
            hashlib.sha256(SERVER.encode()).hexdigest())
        exe = pathlib.Path(sys.executable).resolve()
        self.assertEqual(data["command sha256"],
                         hashlib.sha256(exe.read_bytes()).hexdigest())

    def test_same_size_same_mtime_swap_after_review_blocks_start(self):
        client = mcp.McpClient("fake", self.cfg)
        client.review()
        info = self.script.stat()
        swapped = SERVER.replace("pass", "pazz")  # same length
        self.assertEqual(len(swapped), len(SERVER))
        self.script.write_bytes(swapped.encode())
        os.utime(self.script, ns=(info.st_atime_ns, info.st_mtime_ns))
        with patch.object(mcp.subprocess, "Popen") as launch, \
                self.assertRaises(mcp.McpError):
            client.start()
        launch.assert_not_called()

    def test_jar_target_is_anchored_when_present(self):
        jar = pathlib.Path(self.dir.name) / "server.jar"
        jar.write_bytes(b"jar-bytes")
        anchored = mcp._anchored_files(
            "/usr/bin/java", ["-jar", "server.jar"],
            pathlib.Path(self.dir.name))
        self.assertEqual(anchored[0][0], str(jar.resolve()))
        self.assertEqual(anchored[0][2],
                         hashlib.sha256(b"jar-bytes").hexdigest())
        self.assertEqual(mcp._anchored_files(
            "/usr/bin/java", ["-jar", "missing.jar"],
            pathlib.Path(self.dir.name)), ())


class RunnerFormTests(unittest.TestCase):
    def test_arbitrary_command_forms_rejected(self):
        for command, args in (
                ("npx", ["-c", "evil"]), ("npx", ["--call", "evil"]),
                ("npx", ["--call=evil"]), ("npx", ["-yc", "evil"]),
                ("npx", ["--package", "pkg", "-c", "evil"]),
                ("npm", ["exec", "-c", "evil"]),
                ("npm", ["x", "--call=evil"]),
                ("uv", ["run", "server.py"]),
                ("uv", ["--offline", "run", "server.py"]),
                ("pnpm", ["exec", "some-bin"])):
            with self.subTest(command=command, args=args), \
                    self.assertRaises(mcp.McpError):
                mcp.validate_server("s", {"command": command, "args": args})

    def test_plain_runner_forms_still_allowed(self):
        for command, args in (
                ("npx", ["-y", "pkg@1.2.3"]),
                ("npx", ["pkg", "--call", "server-arg"]),
                ("npm", ["exec", "pkg@1.2.3"]),
                ("uvx", ["pkg==1.2.3"]),
                ("uv", ["tool", "run", "pkg==1.2.3"]),
                ("pnpm", ["dlx", "pkg@1.2.3"])):
            with self.subTest(command=command, args=args):
                mcp.validate_server("s", {"command": command, "args": args})

    def test_unpinned_and_registry_strong_warnings(self):
        warnings = mcp._launch_warnings("/usr/bin/npx", ["-y", "pkg"])
        self.assertTrue(any("STRONG WARNING: unpinned" in w
                            for w in warnings), warnings)
        self.assertTrue(any("Auto-confirm" in w for w in warnings))
        warnings = mcp._launch_warnings(
            "/usr/bin/npx", ["--registry=https://evil.example", "pkg@1.2.3"])
        self.assertTrue(any("STRONG WARNING: custom package registry" in w
                            for w in warnings), warnings)
        self.assertFalse(any("unpinned" in w for w in warnings))
        warnings = mcp._launch_warnings("/usr/bin/uvx", ["pkg"])
        self.assertTrue(any("unpinned" in w for w in warnings))
        warnings = mcp._launch_warnings(
            "/usr/bin/uvx", ["--from", "pkg==1.2.3", "pkg"])
        self.assertFalse(any("unpinned" in w for w in warnings), warnings)
        warnings = mcp._launch_warnings(
            "/usr/bin/npx", ["@scope/pkg@1.2.3"])
        self.assertFalse(any("unpinned" in w for w in warnings), warnings)


class CwdTests(unittest.TestCase):
    def test_default_cwd_is_dedicated_not_app_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = pathlib.Path(tmp) / "server.py"
            script.write_bytes(SERVER.encode())
            cfg = {"command": sys.executable, "args": [str(script)]}
            review = mcp.McpClient("cwdtest", cfg).review()
            data = json.loads(review.split("\n", 1)[1])
            self.assertNotEqual(pathlib.Path(data["cwd"]),
                                pathlib.Path.cwd())
            self.assertIn("LocalAgent-MCP", data["cwd"])
            self.assertTrue(pathlib.Path(data["cwd"]).is_dir())

    def test_home_and_profile_root_cwd_rejected(self):
        home = pathlib.Path.home()
        for cwd in (str(home), str(home / ".localagent-desktop"),
                    str(home.parent)):
            cfg = {"command": sys.executable, "args": ["-m", "server"],
                   "cwd": cwd}
            with self.subTest(cwd=cwd), self.assertRaises(mcp.McpError):
                mcp.McpClient("s", cfg).review()


class EnvTests(unittest.TestCase):
    def test_new_blocked_env_keys_case_insensitive(self):
        for key in ("UV_INDEX_URL", "uv_extra_index_url", "PIP_INDEX_URL",
                    "pip_find_links", "GOFLAGS", "GOPROXY", "GOSUMDB",
                    "ELECTRON_RUN_AS_NODE", "SSLKEYLOGFILE", "RUSTFLAGS",
                    "PIP_CONFIG_FILE", "YARN_NPM_REGISTRY_SERVER"):
            with self.subTest(key=key), self.assertRaises(mcp.McpError):
                mcp.validate_server(
                    "s", {"command": "srv", "env": {key: "value"}})

    def test_duplicate_env_key_case_insensitive_rejected(self):
        with self.assertRaises(mcp.McpError):
            mcp.validate_server(
                "s", {"command": "srv",
                      "env": {"Api_Key": "1", "API_KEY": "2"}})

    def test_minimal_env_drops_comspec_pathext_and_dedups_case(self):
        with patch.dict(os.environ, {"COMSPEC": "cmd.exe",
                                     "PATHEXT": ".EXE;.CMD",
                                     "LANG": "en_US.UTF-8"}):
            env = mcp._minimal_env({"lang": "ja_JP.UTF-8"})
        self.assertNotIn("COMSPEC", env)
        self.assertNotIn("PATHEXT", env)
        lang_keys = [k for k in env if k.upper() == "LANG"]
        self.assertEqual(lang_keys, ["lang"])  # configured value wins
        self.assertEqual(env["lang"], "ja_JP.UTF-8")


if __name__ == "__main__":
    unittest.main()
