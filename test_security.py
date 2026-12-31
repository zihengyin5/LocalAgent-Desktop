"""Pure-logic security regression tests (no Qt, no network)."""
import gzip, json, tempfile, unittest, zlib
from pathlib import Path
import storage, tools, web

class WebHardening(unittest.TestCase):
    def test_gzip_bomb_capped(self):
        body = gzip.compress(b"A" * 50_000_000)
        out = web._decode(body, {"content-encoding": "gzip",
                                 "content-type": "text/plain"})
        self.assertLessEqual(len(out), web.MAX_BYTES * 4)
    def test_deflate_bomb_capped(self):
        body = zlib.compress(b"B" * 50_000_000)
        out = web._decode(body, {"content-encoding": "deflate",
                                 "content-type": "text/plain"})
        self.assertLessEqual(len(out), web.MAX_BYTES * 4)
    def test_localhost_variants_rejected(self):
        for u in ("https://localhost./", "https://x.localhost/",
                  "https://host.internal/", "https://exa mple.com/",
                  "https://example.com/\r\nX: 1", "https://[::1]/",
                  "https://[fe80::1]/"):
            with self.assertRaises(web.WebError, msg=u):
                web.validate_url(u)
    def test_public_ipv6_literal_allowed_by_validator(self):
        host, port, _ = web.validate_url("https://[2606:4700:4700::1111]/")
        self.assertEqual((host, port), ("2606:4700:4700::1111", 443))

class StorageHardening(unittest.TestCase):
    def test_oversized_profile_file_rejected_not_loaded(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "big.json"
            p.write_bytes(b" " * (32 * 1024 * 1024 + 1))
            f = storage.JsonFile(p, {"ok": True}, lambda x: True)
            self.assertTrue(f.error)
            self.assertEqual(f.data, {"ok": True})
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.json"
            f = storage.JsonFile(p, {}, lambda x: isinstance(x, dict))
            f.commit({"a": "记忆"})
            self.assertEqual(json.loads(p.read_text("utf8")), {"a": "记忆"})

class ToolHardening(unittest.TestCase):
    def test_deeply_nested_args_rejected_cleanly(self):
        deep = '{"a":' * 5000 + "1" + "}" * 5000
        with self.assertRaises(tools.ToolError):
            tools.parse_call({"function": {"name": "x", "arguments": deep}})
    def test_oversized_name_rejected(self):
        with self.assertRaises(tools.ToolError):
            tools.parse_call({"function": {"name": "x" * 129, "arguments": {}}})

if __name__ == "__main__":
    unittest.main()
