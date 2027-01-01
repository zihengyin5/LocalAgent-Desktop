import socket
import unittest

import tools as toolreg
import web


def resolver_public(host, port, proto=0):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]


def resolver_private(host, port, proto=0):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.1", port))]


DDG = """
<html><body>
<div class="result"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fpage">Example &amp; Title</a>
<a class="result__snippet">A snippet here</a></div>
<div class="result"><a class="result__a" href="https://127.0.0.1/admin">Bad</a></div>
</body></html>
"""


class Validate(unittest.TestCase):
    def test_rejects_http_and_local_and_creds_and_port(self):
        for url in ("http://example.com/", "https://localhost/",
                    "https://user:pw@example.com/", "https://example.com:8443/",
                    "https://127.0.0.1/", "https://[::1]/", "https://10.0.0.1/",
                    "ftp://example.com/"):
            with self.assertRaises(web.WebError, msg=url):
                web.validate_url(url)

    def test_accepts_public(self):
        host, port, path = web.validate_url("https://example.com/a?b=1")
        self.assertEqual((host, port, path), ("example.com", 443, "/a?b=1"))

    def test_dns_private_blocked(self):
        with self.assertRaises(web.WebError):
            web.resolve_public("evil.example", resolver=resolver_private)

    def test_fetch_redirect_to_private_blocked(self):
        def connector(ip, host, port, path):
            return 302, {"location": "https://127.0.0.1/admin"}, b""
        with self.assertRaises(web.WebError):
            web.fetch("https://example.com/", resolver_public, connector)

    def test_fetch_html_text_and_cap(self):
        body = (b"<html><head><title>T</title><script>x()</script></head>"
                b"<body><nav>menu</nav><p>Hello <b>world</b></p></body></html>")
        def connector(ip, host, port, path):
            self.assertEqual(ip, "93.184.216.34")
            return 200, {"content-type": "text/html; charset=utf-8"}, body
        url, title, text = web.fetch("https://example.com/", resolver_public, connector)
        self.assertEqual(title, "T")
        self.assertIn("Hello world", text)
        self.assertNotIn("menu", text)
        self.assertNotIn("x()", text)

    def test_fetch_rejects_binary(self):
        def connector(ip, host, port, path):
            return 200, {"content-type": "application/octet-stream"}, b"\x00\x01"
        with self.assertRaises(web.WebError):
            web.fetch("https://example.com/", resolver_public, connector)

    def test_parse_search(self):
        results = web.parse_search(DDG)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["url"], "https://example.com/page")
        self.assertEqual(results[0]["snippet"], "A snippet here")


    def test_parse_bing(self):
        markup = ('<h2><a href="https://www.bing.com/ck/a?u=a1aHR0cHM6Ly9leGFtcGxlLmNvbS94">'
                  'Title</a></h2><p class="b_lineclamp2">Snip</p>')
        results = web.parse_search(markup)
        self.assertEqual(results[0]["url"], "https://example.com/x")
        self.assertEqual(results[0]["snippet"], "Snip")

    def test_stacked_encoding_bomb_capped(self):
        import gzip, zlib
        body = gzip.compress(zlib.compress(b"A" * 50_000_000))
        out = web._decode(body, {"content-encoding": "deflate, gzip",
                                 "content-type": "text/plain"})
        self.assertLessEqual(len(out), web.MAX_BYTES * 4)
        with self.assertRaises(web.WebError):
            web._decode(b"x", {"content-encoding": "br",
                               "content-type": "text/plain"})

    def test_fetched_text_bidi_controls_escaped(self):
        body = "<html><body><p>safe\u202eevil</p></body></html>".encode()
        def connector(ip, host, port, path):
            return 200, {"content-type": "text/html; charset=utf-8"}, body
        _, _, text = web.fetch("https://example.com/", resolver_public, connector)
        self.assertNotIn("\u202e", text)
        self.assertIn("\\u202e", text)

    def test_search_flow(self):
        def connector(ip, host, port, path):
            self.assertIn("q=hello", path)
            return 200, {"content-type": "text/html"}, DDG.encode()
        results = web.search("hello", resolver_public, connector)
        self.assertEqual(results[0]["title"], "Example & Title")


class ToolRegistry(unittest.TestCase):
    def test_parse_and_describe(self):
        name, args = toolreg.parse_call(
            {"function": {"name": "web_search", "arguments": '{"query":"x"}'}})
        self.assertEqual((name, args), ("web_search", {"query": "x"}))
        self.assertIn("x", toolreg.describe(name, args))

    def test_unknown_and_bad_args(self):
        with self.assertRaises(toolreg.ToolError):
            toolreg.describe("shell", {"cmd": "rm"})
        with self.assertRaises(toolreg.ToolError):
            toolreg.describe("web_fetch", {"url": "https://127.0.0.1/"})
        with self.assertRaises(toolreg.ToolError):
            toolreg.parse_call({"function": {"name": "web_search",
                                             "arguments": "not json"}})

    def test_specs_gating(self):
        names = [t["function"]["name"] for t in toolreg.specs(False, [])]
        self.assertEqual(names, ["calculate"])
        names = [t["function"]["name"] for t in toolreg.specs(True, [])]
        self.assertIn("web_search", names)


if __name__ == "__main__":
    unittest.main()
