"""Update check, verified ZIP download/stage, folder-swap install."""
import hashlib
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

import updater


def make_zip(entries=None):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in (entries or {
                "LocalAgent/LocalAgent.exe": b"new-exe",
                "LocalAgent/_internal/lib.dll": b"lib"}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


def payload(version="1.0.1", digest=None, url=None, name="LocalAgent-Windows-x64.zip"):
    body = make_zip()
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
        self.assertEqual(release.version, "1.0.1")
        self.assertEqual(release.tag, "v1.0.1")
        self.assertTrue(release.page_url.endswith("/releases/tag/v1.0.1"))

    def test_exact_zip_asset_and_digest_parsed(self):
        data, body = payload()
        release = updater.parse_release(data)
        self.assertEqual(release.asset_name, updater.ASSET_NAME)
        self.assertTrue(release.asset_url.endswith(
            "/releases/download/v1.0.1/" + updater.ASSET_NAME))
        self.assertEqual(release.sha256, hashlib.sha256(body).hexdigest())

    def test_foreign_or_wrong_assets_ignored(self):
        for assets in (
                [{"name": updater.ASSET_NAME, "size": 1,
                  "browser_download_url": "https://evil.example/x.zip",
                  "digest": "sha256:" + "0" * 64}],
                [{"name": "LocalAgent.exe", "size": 1,
                  "browser_download_url":
                  "https://github.com/zihengyin5/LocalAgent-Desktop"
                  "/releases/download/v1.0.1/LocalAgent.exe",
                  "digest": "sha256:" + "0" * 64}],
                "not-a-list", None, [42, {"name": 1}]):
            data, _ = payload()
            data["assets"] = assets
            release = updater.parse_release(data)
            self.assertEqual(release.asset_url, "")
            self.assertEqual(release.sha256, "")

    def test_foreign_page_url_falls_back_to_releases_page(self):
        for url in ("https://evil.example/releases/tag/v0.5.1",
                    "https://github.com/other/repo/releases/tag/v0.5.1",
                    "https://github.com/zihengyin5/LocalAgent-Desktop"
                    "/releases/tag/v9.9.9",
                    "http://github.com/zihengyin5/LocalAgent-Desktop"
                    "/releases/tag/v1.0.1"):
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
        self.assertEqual(release.version, "1.0.1")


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
                             "/releases/tag/v1.0.1")
        release = updater.fetch_latest(get=get)
        self.assertEqual(release.version, "1.0.1")
        self.assertEqual(len(calls), 2)


class DownloadStageTests(unittest.TestCase):
    def test_verified_zip_staged_beside_install(self):
        data, body = payload()
        release = updater.parse_release(data)
        with tempfile.TemporaryDirectory() as tmp:
            install = Path(tmp) / "LocalAgent"
            install.mkdir()
            seen = []
            prepared = updater.prepare_update(
                release, install, progress=seen.append,
                get=lambda *a, **k: FakeResponse(body))
            self.assertEqual(
                (prepared.staged_dir / "LocalAgent.exe").read_bytes(),
                b"new-exe")
            self.assertTrue((prepared.staged_dir / "_internal").is_dir())
            self.assertEqual(seen[-1], 100)
            updater.discard_prepared(prepared)
            self.assertFalse(prepared.zip_path.exists())

    def test_hash_mismatch_discarded(self):
        data, _ = payload()
        release = updater.parse_release(data)
        with tempfile.TemporaryDirectory() as tmp:
            install = Path(tmp) / "LocalAgent"
            install.mkdir()
            with self.assertRaises(updater.UpdateError):
                updater.prepare_update(
                    release, install,
                    get=lambda *a, **k: FakeResponse(b"tampered"))
            self.assertEqual([p.name for p in Path(tmp).iterdir()],
                             ["LocalAgent"])

    def test_zip_slip_rejected(self):
        body = make_zip({"LocalAgent/LocalAgent.exe": b"x",
                         "LocalAgent/_internal/a": b"y",
                         "LocalAgent/../evil.txt": b"z"})
        data, _ = payload(digest="sha256:" + hashlib.sha256(body).hexdigest())
        release = updater.parse_release(data)
        with tempfile.TemporaryDirectory() as tmp:
            install = Path(tmp) / "LocalAgent"
            install.mkdir()
            with self.assertRaises(updater.UpdateError):
                updater.prepare_update(
                    release, install,
                    get=lambda *a, **k: FakeResponse(body))
            self.assertFalse((Path(tmp) / "evil.txt").exists())

    def test_no_digest_no_download(self):
        data, _ = payload(digest="")
        release = updater.parse_release(data)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(updater.UpdateError):
                updater.prepare_update(
                    release, Path(tmp) / "LocalAgent",
                    get=lambda *a, **k: FakeResponse(b"x"))


class InstallTests(unittest.TestCase):
    def _prepared(self, tmp):
        data, body = payload()
        release = updater.parse_release(data)
        install = Path(tmp) / "学校法人" / "LocalAgent"
        install.mkdir(parents=True)
        (install / "LocalAgent.exe").write_bytes(b"old")
        prepared = updater.prepare_update(
            release, install, get=lambda *a, **k: FakeResponse(body))
        return install, prepared

    def test_script_waits_swaps_backs_up_and_relaunches(self):
        with tempfile.TemporaryDirectory() as tmp:
            install, prepared = self._prepared(tmp)
            calls = []
            script = updater.install_and_restart(
                prepared, install / "LocalAgent.exe", pid=4242,
                spawn=lambda *a, **k: calls.append((a, k)))
            text = script.read_text()
            script.read_bytes().decode("ascii")
            self.assertIn("PID eq 4242", text)
            self.assertIn('move "%LOCALAGENT_UPDATE_DST%" '
                          '"%LOCALAGENT_UPDATE_BAK%"', text)
            self.assertIn('move "%LOCALAGENT_UPDATE_SRC%" '
                          '"%LOCALAGENT_UPDATE_DST%"', text)
            self.assertIn(":rollback", text)
            env = calls[0][1]["env"]
            self.assertEqual(env["LOCALAGENT_UPDATE_DST"], str(install))
            self.assertIn(".bak-", env["LOCALAGENT_UPDATE_BAK"])

    def test_install_rejects_bad_pid(self):
        with tempfile.TemporaryDirectory() as tmp:
            install, prepared = self._prepared(tmp)
            for pid in (0, -1, "4242", True):
                with self.assertRaises(updater.UpdateError):
                    updater.install_and_restart(
                        prepared, install / "LocalAgent.exe", pid=pid,
                        spawn=lambda *a, **k: None)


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
                "/releases/tag/v1.0.1",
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


class ExtraCoverageTests(unittest.TestCase):
    def test_cancelled_download_cleans_staging(self):
        import threading
        data, body = payload()
        release = updater.parse_release(data)
        cancel = threading.Event(); cancel.set()
        with tempfile.TemporaryDirectory() as tmp:
            install = Path(tmp) / "LocalAgent"; install.mkdir()
            with self.assertRaises(updater.UpdateError):
                updater.prepare_update(release, install, cancel=cancel,
                    get=lambda *a, **k: FakeResponse(body))
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["LocalAgent"])

    def test_redirect_to_internal_refused(self):
        data, body = payload()
        release = updater.parse_release(data)
        class Redirect(FakeResponse):
            def __init__(self):
                super().__init__(b"", 302)
                self.headers = {"Location": "http://169.254.169.254/latest"}
        with tempfile.TemporaryDirectory() as tmp:
            install = Path(tmp) / "LocalAgent"; install.mkdir()
            with self.assertRaises(updater.UpdateError):
                updater.prepare_update(release, install,
                    get=lambda *a, **k: Redirect())

    def test_redirect_to_github_cdn_followed(self):
        data, body = payload()
        release = updater.parse_release(data)
        calls = []
        class Redirect(FakeResponse):
            def __init__(self):
                super().__init__(b"", 302)
                self.headers = {"Location": "https://release-assets.githubusercontent.com/x?sig=1"}
        def get(url, **kwargs):
            calls.append(url)
            return Redirect() if len(calls) == 1 else FakeResponse(body)
        with tempfile.TemporaryDirectory() as tmp:
            install = Path(tmp) / "LocalAgent"; install.mkdir()
            prepared = updater.prepare_update(release, install, get=get)
            self.assertTrue((prepared.staged_dir / "LocalAgent.exe").is_file())
            updater.discard_prepared(prepared)

    def test_archive_without_exe_or_internal_rejected(self):
        for entries in ({"LocalAgent/_internal/a": b"y"},
                        {"LocalAgent/LocalAgent.exe": b"x"}):
            body = make_zip(entries)
            data, _ = payload(digest="sha256:" + hashlib.sha256(body).hexdigest())
            release = updater.parse_release(data)
            with tempfile.TemporaryDirectory() as tmp:
                install = Path(tmp) / "LocalAgent"; install.mkdir()
                with self.assertRaises(updater.UpdateError):
                    updater.prepare_update(release, install,
                        get=lambda *a, **k: FakeResponse(body))

    def test_prepare_rejects_bad_release_and_folder(self):
        data, body = payload()
        release = updater.parse_release(data)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(updater.UpdateError):
                updater.prepare_update(release, Path(tmp) / "missing" / "LocalAgent",
                    get=lambda *a, **k: FakeResponse(body))
        bad = updater.Release("1.0.1", "v1.0.1", "x", "", updater.RELEASES_URL)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(updater.UpdateError):
                updater.prepare_update(bad, Path(tmp) / "LocalAgent")

    def test_install_rejects_wrong_target_and_tampered_zip(self):
        data, body = payload()
        release = updater.parse_release(data)
        with tempfile.TemporaryDirectory() as tmp:
            install = Path(tmp) / "LocalAgent"; install.mkdir()
            (install / "LocalAgent.exe").write_bytes(b"old")
            prepared = updater.prepare_update(release, install,
                get=lambda *a, **k: FakeResponse(body))
            with self.assertRaises(updater.UpdateError):
                updater.install_and_restart(prepared, install / "Other.exe",
                    pid=4242, spawn=lambda *a, **k: None)
            prepared.zip_path.write_bytes(b"tampered")
            with self.assertRaises(updater.UpdateError):
                updater.install_and_restart(prepared, install / "LocalAgent.exe",
                    pid=4242, spawn=lambda *a, **k: None)
            updater.discard_prepared(prepared)
