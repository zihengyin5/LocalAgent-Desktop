"""Update check: version compare, release parsing, notify-only."""
import hashlib
import tempfile
import unittest

import updater


def payload(version="0.5.1", digest=None, url=None, name="LocalAgent.exe"):
    body = b"fake-exe-bytes"
    return {
        "tag_name": "v" + version,
        "name": "LocalAgent Desktop v" + version,
        "body": "notes",
        "draft": False,
        "prerelease": False,
        "html_url": ("https://github.com/zihengyin5/LocalAgent-Desktop"
                     f"/releases/tag/v{version}"),
        "assets": [{
            "name": name,
            "size": len(body),
            "browser_download_url": url or (
                "https://github.com/zihengyin5/LocalAgent-Desktop"
                f"/releases/download/v{version}/{name}"),
            "digest": digest if digest is not None
            else "sha256:" + hashlib.sha256(body).hexdigest(),
        }],
    }, body


class FakeResponse:
    def __init__(self, body, status=200):
        self.body, self.status_code = body, status

    def iter_content(self, _size):
        yield self.body

    def close(self):
        pass


class VersionTests(unittest.TestCase):
    def test_parse_and_compare(self):
        self.assertEqual(updater.parse_version("v1.2.3"), (1, 2, 3))
        self.assertIsNone(updater.parse_version("1.2"))
        self.assertIsNone(updater.parse_version("v1.2.3-beta"))
        self.assertTrue(updater.is_newer("0.5.1", "0.5.0"))
        self.assertFalse(updater.is_newer("0.5.0", "0.5.0"))
        self.assertFalse(updater.is_newer("0.4.9", "0.5.0"))


class ReleaseTests(unittest.TestCase):
    def test_parse_release(self):
        data, _ = payload()
        release = updater.parse_release(data)
        self.assertEqual(release.version, "0.5.1")
        self.assertEqual(release.tag, "v0.5.1")
        self.assertTrue(release.page_url.endswith("/releases/tag/v0.5.1"))

    def test_assets_are_ignored(self):
        # Regression: in-app download/install is disabled for unsigned
        # builds, so asset names/URLs/digests must not be parsed or
        # exposed to the UI at all -- whatever the payload carries.
        for assets in (
                payload()[0]["assets"],
                [{"name": "LocalAgent.exe", "size": 1,
                  "browser_download_url": "https://evil.example/x.exe",
                  "digest": "sha256:" + "0" * 64}],
                "not-a-list", None, [42, {"name": 1}]):
            data, _ = payload()
            data["assets"] = assets
            release = updater.parse_release(data)
            self.assertEqual(release.version, "0.5.1")
            for field in ("asset_name", "asset_url", "asset_size", "sha256"):
                self.assertFalse(hasattr(release, field), field)
        self.assertFalse(hasattr(updater, "download"))
        self.assertFalse(hasattr(updater, "install_and_restart"))

    def test_foreign_page_url_falls_back_to_releases_page(self):
        for url in ("https://evil.example/releases/tag/v0.5.1",
                    "https://github.com/other/repo/releases/tag/v0.5.1",
                    "https://github.com/zihengyin5/LocalAgent-Desktop"
                    "/releases/tag/v9.9.9",
                    "http://github.com/zihengyin5/LocalAgent-Desktop"
                    "/releases/tag/v0.5.1"):
            data, _ = payload()
            data["html_url"] = url
            self.assertEqual(updater.parse_release(data).page_url,
                             updater.RELEASES_URL, url)

    def test_prerelease_rejected(self):
        data, _ = payload()
        data["prerelease"] = True
        with self.assertRaises(updater.UpdateError):
            updater.parse_release(data)

    def test_fetch_latest(self):
        import json
        data, _ = payload()
        release = updater.fetch_latest(
            get=lambda *a, **k: FakeResponse(json.dumps(data).encode()))
        self.assertEqual(release.version, "0.5.1")


class FallbackTests(unittest.TestCase):
    def test_rate_limited_api_falls_back_to_tag_redirect(self):
        class Resp(FakeResponse):
            def __init__(self, status, location=""):
                super().__init__(b"", status)
                self.headers = {"Location": location}
        calls = []
        def get(url, **kwargs):
            calls.append(url)
            if "api.github.com" in url:
                return Resp(403)
            return Resp(302, "https://github.com/zihengyin5/LocalAgent-Desktop"
                             "/releases/tag/v0.5.1")
        release = updater.fetch_latest(get=get)
        self.assertEqual(release.version, "0.5.1")
        self.assertEqual(len(calls), 2)


class StateTests(unittest.TestCase):
    def test_throttle_and_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = updater.UpdateState(tmp)
            self.assertTrue(state.due(now=10**9))
            state.record(now=10**9, skipped="0.5.1")
            self.assertFalse(state.due(now=10**9 + 60))
            self.assertTrue(state.due(now=10**9 + updater.CHECK_INTERVAL))
            self.assertTrue(state.skipped("0.5.1"))
            self.assertFalse(state.skipped("0.5.2"))


class HardeningTests(unittest.TestCase):
    def test_huge_version_tag_rejected_not_crashing(self):
        self.assertIsNone(updater.parse_version("v" + "9" * 5000 + ".1.2"))
        data, _ = payload()
        data["tag_name"] = "v" + "9" * 5000 + ".1.2"
        with self.assertRaises(updater.UpdateError):
            updater.parse_release(data)

    def test_page_url_traversal_and_credentials_ignored(self):
        for url in (
                "https://github.com/zihengyin5/LocalAgent-Desktop/releases"
                "/tag/../tag/v0.5.1",
                "https://user@github.com/zihengyin5/LocalAgent-Desktop"
                "/releases/tag/v0.5.1",
                "https://github.com/zihengyin5/LocalAgent-Desktop/releases"
                "/tag/%2e%2e/v0.5.1",
                "https://github.com/zihengyin5/LocalAgent-Desktop/releases"
                "/tag/v0.5.1?next=https://evil.example"):
            data, _ = payload()
            data["html_url"] = url
            self.assertEqual(updater.parse_release(data).page_url,
                             updater.RELEASES_URL, url)

    def test_api_redirect_to_internal_refused(self):
        class Redirect(FakeResponse):
            def __init__(self):
                super().__init__(b"", 302)
                self.headers = {"Location": "http://169.254.169.254/latest"}

        with self.assertRaises(updater.UpdateError):
            updater.fetch_latest(get=lambda *a, **k: Redirect())

    def test_future_last_check_does_not_suppress_updates(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = updater.UpdateState(tmp)
            state.record(now=10**9 + 10 * updater.CHECK_INTERVAL)
            self.assertTrue(state.due(now=10**9))


if __name__ == "__main__":
    unittest.main()
