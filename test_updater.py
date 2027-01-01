"""Update check: version compare, release parsing, verified download."""
import hashlib
import tempfile
import unittest
from pathlib import Path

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
    def test_parse_release_picks_exe_and_digest(self):
        data, body = payload()
        release = updater.parse_release(data)
        self.assertEqual(release.version, "0.5.1")
        self.assertEqual(release.asset_name, "LocalAgent.exe")
        self.assertEqual(release.sha256, hashlib.sha256(body).hexdigest())

    def test_foreign_asset_url_is_ignored(self):
        data, _ = payload(url="https://evil.example/LocalAgent.exe")
        release = updater.parse_release(data)
        self.assertEqual(release.asset_url, "")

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
        self.assertEqual(release.asset_url, "")  # page-only prompt
        self.assertEqual(len(calls), 2)


class DownloadTests(unittest.TestCase):
    def test_verified_download(self):
        data, body = payload()
        release = updater.parse_release(data)
        with tempfile.TemporaryDirectory() as tmp:
            path = updater.download(
                release, folder=tmp,
                get=lambda *a, **k: FakeResponse(body))
            self.assertEqual(path.read_bytes(), body)
            self.assertEqual(path.name, "LocalAgent-0.5.1.exe")

    def test_hash_mismatch_discarded(self):
        data, _ = payload()
        release = updater.parse_release(data)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(updater.UpdateError):
                updater.download(release, folder=tmp,
                                 get=lambda *a, **k: FakeResponse(b"tampered"))
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_no_digest_no_download(self):
        data, _ = payload(digest="")
        release = updater.parse_release(data)
        with self.assertRaises(updater.UpdateError):
            updater.download(release, get=lambda *a, **k: FakeResponse(b"x"))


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


class InstallTests(unittest.TestCase):
    def test_script_waits_copies_and_relaunches(self):
        with tempfile.TemporaryDirectory() as tmp:
            downloaded = Path(tmp) / "LocalAgent-0.5.1.exe"
            downloaded.write_bytes(b"new")
            calls = []
            script = updater.install_and_restart(
                downloaded, target=Path(tmp) / "LocalAgent.exe", pid=4242,
                spawn=lambda *a, **k: calls.append((a, k)),
                sha256=hashlib.sha256(b"new").hexdigest())
            text = script.read_text()
            self.assertIn("PID eq 4242", text)
            self.assertIn('copy /Y "%LOCALAGENT_UPDATE_SRC%" '
                          '"%LOCALAGENT_UPDATE_DST%"', text)
            self.assertTrue(calls[0][0][0][0].endswith("cmd.exe"))
            self.assertEqual(calls[0][0][0][1], "/c")

    def test_chinese_japanese_space_paths_via_environment(self):
        # Regression: paths used to be embedded in the .bat as ASCII,
        # which raised UnicodeEncodeError (or corrupted under the OEM
        # codepage) for e.g. OneDrive - 学校法人… folders.
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "学校法人 田村学園" / "デスクトップ (1)"
            folder.mkdir(parents=True)
            downloaded = folder / "LocalAgent-0.6.0.exe"
            downloaded.write_bytes(b"new")
            target = folder / "LocalAgent 本体.exe"
            target.write_bytes(b"old")
            calls = []
            script = updater.install_and_restart(
                downloaded, target=target, pid=4242,
                spawn=lambda *a, **k: calls.append((a, k)),
                sha256=hashlib.sha256(b"new").hexdigest())
            raw = script.read_bytes()
            raw.decode("ascii")  # script itself must stay pure ASCII
            env = calls[0][1]["env"]
            self.assertEqual(env["LOCALAGENT_UPDATE_SRC"], str(downloaded))
            self.assertEqual(env["LOCALAGENT_UPDATE_DST"], str(target))
            self.assertEqual(env["LOCALAGENT_UPDATE_BAK"], str(target) + ".bak")

    def test_rollback_backup_and_size_check_in_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            downloaded = Path(tmp) / "LocalAgent-0.6.0.exe"
            downloaded.write_bytes(b"new")
            calls = []
            script = updater.install_and_restart(
                downloaded, target=Path(tmp) / "LocalAgent.exe", pid=4242,
                spawn=lambda *a, **k: calls.append((a, k)),
                sha256=hashlib.sha256(b"new").hexdigest())
            text = script.read_text()
            # Backup before overwrite, size verify, restore on failure.
            self.assertLess(text.index("LOCALAGENT_UPDATE_BAK"),
                            text.index(":copy_new"))
            self.assertIn("SRC_SIZE", text)
            self.assertIn(":rollback", text)
            self.assertIn('copy /Y "%LOCALAGENT_UPDATE_BAK%" '
                          '"%LOCALAGENT_UPDATE_DST%"', text)

    def test_install_rejects_bad_pid_and_same_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            downloaded = Path(tmp) / "LocalAgent.exe"
            downloaded.write_bytes(b"new")
            for pid in (0, -1, "4242", True):
                with self.assertRaises(updater.UpdateError):
                    updater.install_and_restart(
                        downloaded, target=Path(tmp) / "Other.exe", pid=pid,
                        spawn=lambda *a, **k: None)
            with self.assertRaises(updater.UpdateError):
                updater.install_and_restart(
                    downloaded, target=downloaded, pid=4242,
                    spawn=lambda *a, **k: None)


class HardeningTests(unittest.TestCase):
    def test_huge_version_tag_rejected_not_crashing(self):
        self.assertIsNone(updater.parse_version("v" + "9" * 5000 + ".1.2"))
        data, _ = payload()
        data["tag_name"] = "v" + "9" * 5000 + ".1.2"
        with self.assertRaises(updater.UpdateError):
            updater.parse_release(data)

    def test_release_url_traversal_and_credentials_ignored(self):
        for url in (
                "https://github.com/zihengyin5/LocalAgent-Desktop/releases"
                "/download/v0.5.1/../../other.exe",
                "https://user@github.com/zihengyin5/LocalAgent-Desktop"
                "/releases/download/v0.5.1/LocalAgent.exe",
                "https://github.com/zihengyin5/LocalAgent-Desktop/releases"
                "/download/%2e%2e/LocalAgent.exe"):
            data, _ = payload(url=url)
            self.assertEqual(updater.parse_release(data).asset_url, "", url)

    def test_download_redirect_to_internal_refused(self):
        data, _ = payload()
        release = updater.parse_release(data)

        class Redirect(FakeResponse):
            def __init__(self):
                super().__init__(b"", 302)
                self.headers = {"Location": "http://169.254.169.254/latest"}

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(updater.UpdateError):
                updater.download(release, folder=tmp,
                                 get=lambda *a, **k: Redirect())
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_download_redirect_to_github_cdn_followed(self):
        data, body = payload()
        release = updater.parse_release(data)
        calls = []

        class Redirect(FakeResponse):
            def __init__(self):
                super().__init__(b"", 302)
                self.headers = {"Location":
                                "https://release-assets.githubusercontent.com"
                                "/x?sig=abc"}

        def get(url, **kwargs):
            calls.append(url)
            return Redirect() if len(calls) == 1 else FakeResponse(body)

        with tempfile.TemporaryDirectory() as tmp:
            path = updater.download(release, folder=tmp, get=get)
            self.assertEqual(path.read_bytes(), body)

    def test_cancelled_download_leaves_no_partial(self):
        import threading
        data, body = payload()
        release = updater.parse_release(data)
        cancel = threading.Event()
        cancel.set()
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(updater.UpdateError):
                updater.download(release, folder=tmp, cancel=cancel,
                                 get=lambda *a, **k: FakeResponse(body))
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_future_last_check_does_not_suppress_updates(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = updater.UpdateState(tmp)
            state.record(now=10**9 + 10 * updater.CHECK_INTERVAL)
            self.assertTrue(state.due(now=10**9))


if __name__ == "__main__":
    unittest.main()
