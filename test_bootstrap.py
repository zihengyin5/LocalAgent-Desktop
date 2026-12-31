import os, tempfile, threading, time, unittest
import os as _os, unittest as _u
if _os.name=='nt': raise _u.SkipTest('bisect-gui')
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import bootstrap, core
from qt_test_support import require_qt


class FindTests(unittest.TestCase):
    def test_windows_install_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "Programs" / "Ollama" / "ollama.exe"
            exe.parent.mkdir(parents=True)
            exe.touch()
            found = bootstrap.find_ollama(
                env={"LOCALAPPDATA": tmp},
                which=lambda name: None,
                platform="win32",
            )
            self.assertEqual(found, exe)

    def test_missing(self):
        self.assertIsNone(
            bootstrap.find_ollama(env={}, which=lambda name: None, platform="win32")
        )

    def test_needs_setup_states(self):
        with patch.object(bootstrap, "is_online", return_value=True), patch.object(
            bootstrap, "installed_models", return_value=["qwen2.5:7b"]
        ):
            self.assertEqual(bootstrap.needs_setup(), "")
        with patch.object(bootstrap, "is_online", return_value=True), patch.object(
            bootstrap, "installed_models", return_value=[]
        ):
            self.assertEqual(bootstrap.needs_setup(), "model")
        with patch.object(bootstrap, "is_online", return_value=False), patch.object(
            bootstrap, "find_ollama", return_value=Path("ollama")
        ):
            self.assertEqual(bootstrap.needs_setup(), "start")
        with patch.object(bootstrap, "is_online", return_value=False), patch.object(
            bootstrap, "find_ollama", return_value=None
        ):
            self.assertEqual(bootstrap.needs_setup(), "install")


class FakeResponse:
    def __init__(self, url="https://ollama.com/download/OllamaSetup.exe"):
        self.status_code = 200
        self.url = url
        self.headers = {"Content-Length": "6"}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def raise_for_status(self):
        pass

    def iter_content(self, size):
        yield b"abc"
        yield b"def"


class DownloadTests(unittest.TestCase):
    def test_redirect_checked_before_request(self):
        for target in ("http://ollama.com/x", "https://foreign.example/x"):
            redirect = FakeResponse()
            redirect.status_code = 302
            redirect.headers = {"Location": target}
            get = Mock(return_value=redirect)
            with tempfile.TemporaryDirectory() as tmp, self.assertRaises(bootstrap.BootstrapError):
                bootstrap.download_installer(Path(tmp) / "setup.exe", get=get)
            get.assert_called_once()
            self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_truncated_download_preserves_previous_file(self):
        response = FakeResponse()
        response.headers["Content-Length"] = "10"
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "setup.exe"
            dest.write_bytes(b"previous")
            with self.assertRaises(bootstrap.BootstrapError):
                bootstrap.download_installer(dest, get=Mock(return_value=response))
            self.assertEqual(dest.read_bytes(), b"previous")
            self.assertFalse(dest.with_suffix(".exe.part").exists())

    def test_download_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "OllamaSetup.exe"
            seen = []
            bootstrap.download_installer(
                dest,
                progress=lambda stage, percent: seen.append((stage, percent)),
                get=lambda *a, **k: FakeResponse(),
            )
            self.assertEqual(dest.read_bytes(), b"abcdef")
            self.assertEqual(seen[-1], ("download_installer", 100))

    def test_download_rejects_foreign_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "OllamaSetup.exe"
            with self.assertRaises(bootstrap.BootstrapError):
                bootstrap.download_installer(
                    dest, get=lambda *a, **k: FakeResponse("https://evil.example/x.exe")
                )
            self.assertFalse(dest.exists())

    def test_download_cancel_cleans_part(self):
        cancel = threading.Event()
        cancel.set()
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "OllamaSetup.exe"
            with self.assertRaises(bootstrap.BootstrapCancelled):
                bootstrap.download_installer(
                    dest, cancel=cancel, get=lambda *a, **k: FakeResponse()
                )
            self.assertFalse(dest.exists())
            self.assertFalse(dest.with_suffix(".exe.part").exists())


class InstallTests(unittest.TestCase):
    def test_verify_signature(self):
        ok = Mock(returncode=0, stdout="Valid\nCN=Ollama Inc., O=Ollama Inc.\n")
        bootstrap.verify_signature(Path("OllamaSetup.exe"), run=lambda *a, **k: ok)
        bad = Mock(returncode=0, stdout="Valid\nCN=Someone Else\n")
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap.verify_signature(Path("OllamaSetup.exe"), run=lambda *a, **k: bad)
        invalid = Mock(returncode=0, stdout="HashMismatch\nCN=Ollama Inc.\n")
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap.verify_signature(
                Path("OllamaSetup.exe"), run=lambda *a, **k: invalid
            )

    def test_lookalike_signer_rejected(self):
        for subject in ("CN=Ollama Inc., O=Not Ollama Inc.", "O=Ollama Inc. Other"):
            run = Mock(return_value=Mock(returncode=0, stdout="Valid\n" + subject))
            with self.assertRaises(bootstrap.BootstrapError):
                bootstrap.verify_signature(Path("setup.exe"), run=run)

    def test_cancel_before_install(self):
        cancel = threading.Event()
        cancel.set()
        popen = Mock()
        with self.assertRaises(bootstrap.BootstrapCancelled):
            bootstrap.install_windows(Path("setup.exe"), cancel, popen)
        popen.assert_not_called()

    def test_silent_install(self):
        proc = Mock()
        proc.poll.return_value = 0
        proc.returncode = 0
        calls = []

        def popen(args, **kwargs):
            calls.append(args)
            return proc

        bootstrap.install_windows(Path("OllamaSetup.exe"), popen=popen)
        self.assertIn("/VERYSILENT", calls[0])
        proc.returncode = 1
        with self.assertRaises(bootstrap.BootstrapError):
            bootstrap.install_windows(Path("OllamaSetup.exe"), popen=popen)


class EnsureTests(unittest.TestCase):
    def test_malformed_model_list_does_not_trigger_a_download(self):
        with patch.object(bootstrap, "is_online", return_value=True), patch.object(
            core, "local_request"
        ) as request, patch.object(bootstrap, "pull_model") as pull:
            response = request.return_value.__enter__.return_value
            for invalid in ("", {}, [{"name": " "}]):
                response.json.return_value = {"models": invalid}
                with self.assertRaises(ValueError):
                    bootstrap.ensure_ready()
            pull.assert_not_called()

    def test_cancel_during_start_probe_prevents_launch(self):
        cancel = threading.Event()

        def probe():
            if online.call_count == 2:
                cancel.set()
            return False

        with patch.object(bootstrap, "is_online", side_effect=probe) as online, patch.object(
            bootstrap, "find_ollama", return_value=Path("ollama")
        ), patch.object(bootstrap, "start_server") as start:
            with self.assertRaises(bootstrap.BootstrapCancelled):
                bootstrap.ensure_ready(cancel=cancel)
            start.assert_not_called()

    def test_failed_probe_does_not_download(self):
        with patch.object(bootstrap, "is_online", return_value=True), patch.object(
            core, "models", side_effect=TimeoutError
        ), patch.object(bootstrap, "pull_model") as pull:
            with self.assertRaises(TimeoutError):
                bootstrap.ensure_ready()
            pull.assert_not_called()

    def test_wrong_model_after_pull(self):
        with patch.object(bootstrap, "is_online", return_value=True), patch.object(
            core, "models", side_effect=[[], ["other:7b"]]
        ), patch.object(bootstrap, "pull_model"):
            with self.assertRaises(bootstrap.BootstrapError):
                bootstrap.ensure_ready()

    def test_installer_started_server(self):
        with patch.object(bootstrap.sys, "platform", "win32"), patch.object(
            bootstrap, "is_online", side_effect=[False, True]
        ), patch.object(bootstrap, "find_ollama", side_effect=[None, Path("ollama.exe")]), patch.object(
            bootstrap, "download_installer"
        ), patch.object(bootstrap, "verify_signature"), patch.object(
            bootstrap, "install_windows"
        ), patch.object(bootstrap, "start_server") as start, patch.object(
            core, "models", return_value=["local:7b"]
        ):
            self.assertEqual(bootstrap.ensure_ready(), "local:7b")
            start.assert_not_called()

    def test_already_ready(self):
        with patch.object(bootstrap, "is_online", return_value=True), patch.object(
            bootstrap, "installed_models", return_value=["llama3:8b"]
        ), patch.object(bootstrap, "pull_model") as pull:
            self.assertEqual(bootstrap.ensure_ready(), "llama3:8b")
            pull.assert_not_called()

    def test_online_without_model_pulls_default(self):
        with patch.object(bootstrap, "is_online", return_value=True), patch.object(
            bootstrap, "installed_models", side_effect=[[], ["qwen2.5:7b"]]
        ), patch.object(bootstrap, "pull_model") as pull:
            self.assertEqual(bootstrap.ensure_ready(), "qwen2.5:7b")
            pull.assert_called_once()
            self.assertEqual(pull.call_args.args[0], "qwen2.5:7b")

    def test_installed_but_not_running_starts_server(self):
        with patch.object(bootstrap, "is_online", return_value=False), patch.object(
            bootstrap, "find_ollama", return_value=Path("ollama.exe")
        ), patch.object(bootstrap, "start_server") as start, patch.object(
            bootstrap, "wait_online", return_value=True
        ), patch.object(
            bootstrap, "installed_models", return_value=["qwen2.5:7b"]
        ):
            self.assertEqual(bootstrap.ensure_ready(), "qwen2.5:7b")
            start.assert_called_once()

    def test_missing_on_non_windows_is_clear_error(self):
        with patch.object(bootstrap, "is_online", return_value=False), patch.object(
            bootstrap, "find_ollama", return_value=None
        ), patch.object(bootstrap.sys, "platform", "linux"):
            with self.assertRaises(bootstrap.BootstrapError):
                bootstrap.ensure_ready()

    def test_full_windows_provisioning_order(self):
        order = []
        with patch.object(bootstrap, "is_online", return_value=False), patch.object(
            bootstrap, "find_ollama", side_effect=[None, Path("ollama.exe")]
        ), patch.object(
            bootstrap,
            "download_installer",
            side_effect=lambda *a, **k: order.append("download"),
        ), patch.object(
            bootstrap,
            "verify_signature",
            side_effect=lambda *a, **k: order.append("verify"),
        ), patch.object(
            bootstrap,
            "install_windows",
            side_effect=lambda *a, **k: order.append("install"),
        ), patch.object(
            bootstrap, "start_server", side_effect=lambda *a, **k: order.append("start")
        ), patch.object(
            bootstrap, "wait_online", return_value=True
        ), patch.object(
            bootstrap, "installed_models", side_effect=[[], ["qwen2.5:7b"]]
        ), patch.object(
            bootstrap, "pull_model", side_effect=lambda *a, **k: order.append("pull")
        ), patch.object(
            bootstrap.sys, "platform", "win32"
        ):
            self.assertEqual(bootstrap.ensure_ready(), "qwen2.5:7b")
        self.assertEqual(order, ["download", "verify", "install", "start", "pull"])

    def test_pull_progress(self):
        events = [
            {"status": "pulling", "total": 200, "completed": 50},
            {"status": "success"},
        ]
        seen = []
        with patch.object(core, "stream", return_value=iter(events)):
            bootstrap.pull_model(
                progress=lambda stage, percent, detail: seen.append((stage, percent))
            )
        self.assertEqual(seen[0], ("pull", 25))

    def test_marker_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "setup.json"
            self.assertEqual(bootstrap.load_marker(path), {})
            bootstrap.save_marker(path, setup_done=True)
            self.assertTrue(bootstrap.load_marker(path)["setup_done"])


class WindowSetupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global main, app
        require_qt()
        import main
        app = main.QApplication.instance() or main.QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Path(tmp.name) / "chat.json"
        p = patch.object(main, "STORE", self.store)
        p.start()
        self.addCleanup(p.stop)
        self.w = main.Window()
        self.addCleanup(self.w.close)

    def until(self, condition):
        end = time.monotonic() + 6
        while not condition() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())

    def test_cancel_unlocks_draft_and_permits_retry(self):
        def wait_for_cancel(progress, cancel):
            cancel.wait(3)
            raise bootstrap.BootstrapCancelled

        self.w.confirm = lambda text: True
        self.w.prompt.setPlainText("draft")
        with patch.object(bootstrap, "needs_setup", return_value="model"), patch.object(
            bootstrap, "ensure_ready", side_effect=wait_for_cancel
        ), patch.object(main.sys, "platform", "win32"):
            self.w.connection(True)
            self.w.maybe_bootstrap(force=True)
            self.until(lambda: self.w._bootstrap_locked)
            self.w.send()
            self.assertIsNone(self.w.worker)
            self.w.cancelDownload()
            self.until(lambda: self.w.bootstrap_worker is None)
            self.assertTrue(self.w.sendButton.isEnabled())
            self.assertEqual(self.w.prompt.toPlainText(), "draft")
            self.assertFalse(self.w.install.isHidden())

    def test_ready_lists_all_models_in_one_probe(self):
        names = ["llama3:8b", bootstrap.DEFAULT_MODEL]
        with patch.object(bootstrap, "is_online", return_value=True), patch.object(
            core, "models", return_value=names
        ) as models:
            self.w.maybe_bootstrap()
            self.until(lambda: self.w.bootstrap_worker is None)
        models.assert_called_once()
        self.assertEqual(self.w.model.count(), len(names))
        self.assertEqual(self.w.model.currentText(), bootstrap.DEFAULT_MODEL)

    def test_manual_refresh_supersedes_slow_setup_check(self):
        release = threading.Event()

        def stale_check(models):
            release.wait(3)
            models.append("old")
            return ""

        with patch.object(bootstrap, "needs_setup", side_effect=stale_check), patch.object(
            core, "models", return_value=["new"]
        ):
            self.w.maybe_bootstrap()
            try:
                self.w.refresh()
                self.until(lambda: self.w.worker is None)
            finally:
                release.set()
            self.until(lambda: self.w.bootstrap_worker is None)
        self.assertEqual(self.w.model.currentText(), "new")
        self.assertEqual(bootstrap.load_marker(self.w.setup_marker()), {})

    def test_setup_marker_io_error_recovers(self):
        self.w.confirm = lambda text: False
        with patch.object(bootstrap, "needs_setup", return_value="install"), patch.object(
            bootstrap, "save_marker", side_effect=PermissionError
        ):
            self.w.maybe_bootstrap()
            self.until(lambda: self.w.bootstrap_worker is None)
            self.assertIn("setup.json", self.w.status.text())

    def test_confirm_runs_setup_and_marks_done(self):
        self.w.confirm = lambda text: True
        with patch.object(bootstrap, "needs_setup", return_value="model"), patch.object(
            bootstrap, "ensure_ready", return_value="qwen2.5:7b"
        ) as ensure, patch.object(core, "models", return_value=["qwen2.5:7b"]):
            self.w.maybe_bootstrap(force=True)
            self.until(lambda: self.w.bootstrap_worker is None and self.w.worker is None)
        ensure.assert_called_once()
        marker = bootstrap.load_marker(self.w.setup_marker())
        self.assertTrue(marker["setup_done"])
        self.assertEqual(self.w.model.currentText(), "qwen2.5:7b")

    def test_decline_marks_declined_and_skips_next_time(self):
        self.w.confirm = lambda text: False
        with patch.object(bootstrap, "needs_setup", return_value="install"), patch.object(
            bootstrap, "ensure_ready"
        ) as ensure:
            self.w.maybe_bootstrap()
            self.until(lambda: self.w.bootstrap_worker is None)
            ensure.assert_not_called()
            self.assertTrue(
                bootstrap.load_marker(self.w.setup_marker())["setup_declined"]
            )
            # Automatic prompt does not repeat; manual retry still can.
            self.w.maybe_bootstrap()
            self.assertIsNone(self.w.bootstrap_worker)


if __name__ == "__main__":
    unittest.main()
