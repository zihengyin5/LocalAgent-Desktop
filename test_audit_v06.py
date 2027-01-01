"""Regression tests for the v0.6 Codex audit (14 items)."""
import io
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import require_qt
require_qt()

import bootstrap
import core
import main
import mcp
import memory
import storage
import updater

app = main.QApplication.instance() or main.QApplication([])


class WindowCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "chat.json"
        p = patch.object(main, "STORE", self.path)
        p.start()
        self.addCleanup(p.stop)
        self.w = main.Window()
        self.addCleanup(self._close)

    def _close(self):
        self.w.flush_save(5)
        self.w.close()
        app.processEvents()

    def until(self, condition, timeout=10):
        end = time.monotonic() + timeout
        while not condition() and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())


class UpdateLifecycleTests(WindowCase):
    def test_no_in_app_install_until_signed(self):
        self.assertFalse(hasattr(updater, "install_and_restart"))


class CatalogTests(WindowCase):
    def test_suggested_model_not_marked_installed(self):  # item 11
        self.assertEqual(self.w.installed_models, [])
        panel = main.ModelCatalogPanel(self.w, self.w.installed_models,
                                       self.w.stats)
        self.addCleanup(panel.close)
        for row in range(panel.entries.count()):
            self.assertNotIn("✓", panel.entries.item(row).text())
        panel2 = main.ModelCatalogPanel(self.w, [self.w.suggest],
                                        self.w.stats)
        self.addCleanup(panel2.close)
        marked = [panel2.entries.item(r).text()
                  for r in range(panel2.entries.count())
                  if "✓" in panel2.entries.item(r).text()]
        self.assertEqual(len(marked), 1)
        self.assertIn(self.w.suggest, marked[0])

    def test_open_catalog_pulls_unverified_model(self):  # item 11
        chosen = self.w.suggest

        class FakePanel:
            def __init__(self, window, installed, stats):
                self.chosen = chosen

            def exec(self):
                return True

        with patch.object(main, "ModelCatalogPanel", FakePanel), \
                patch.object(self.w, "confirmPull") as pull:
            self.w.open_catalog()
            pull.assert_called_once_with(chosen)
            self.w.installed_models = [chosen]
            self.w.open_catalog()
            pull.assert_called_once()  # now selected, not re-pulled
            self.assertEqual(self.w.model.currentText(), chosen)


class AppearanceTests(WindowCase):
    def test_quick_close_persists_opacity(self):  # item 12
        panel = main.SettingsPanel(self.w)
        panel.slider.setValue(85)
        panel.reject()  # well inside the 250ms debounce window
        self.assertEqual(self.w.memory.glass_opacity, 85)
        panel2 = main.SettingsPanel(self.w)
        panel2.slider.setValue(70)
        panel2.close()
        self.assertEqual(self.w.memory.glass_opacity, 70)
        self.assertEqual(memory.MemoryStore(self.dir).glass_opacity, 70)


class RecordsTests(unittest.TestCase):
    def test_non_chunked_reads_in_bulk_via_read1(self):  # item 13
        body = b"".join(b'{"n":%d}\n' % i for i in range(2000))
        from urllib3 import HTTPResponse
        raw = HTTPResponse(body=io.BytesIO(body), preload_content=False,
                           headers={"Content-Length": str(len(body))})
        sizes = []
        original = raw.read1

        def recording_read1(amt=None, decode_content=None):
            sizes.append(amt)
            return original(amt, decode_content=decode_content)

        raw.read1 = recording_read1
        response = Mock()
        response.headers = {"Content-Length": str(len(body))}
        response.raw = raw
        lines = list(core.records(response, threading.Event()))
        self.assertEqual(len(lines), 2000)
        self.assertTrue(sizes)
        self.assertTrue(all(size == 65536 for size in sizes))
        self.assertLess(len(sizes), 100)

    def test_chunked_iter_content_chunk_size(self):  # item 13
        response = Mock()
        response.headers = {"Transfer-Encoding": "chunked"}
        response.raw = object()
        response.iter_content.return_value = [b'{"done":true}\n']
        self.assertEqual(list(core.records(response, threading.Event())),
                         [b'{"done":true}\n'])
        response.iter_content.assert_called_once_with(chunk_size=65536)


class QuestionFactTests(unittest.TestCase):
    def test_questions_are_not_learned_as_facts(self):  # item 14
        for text in ("我叫什么？", "我住在哪里？", "我喜欢什么？",
                     "私の名前は何ですか", "私は何が好きですか",
                     "My name is what?", "I like what?",
                     "Where do I live?"):
            self.assertEqual(memory.extract(text), [], text)
        for text in ("我叫小明", "私の名前は小明です", "My name is Ada"):
            self.assertEqual(memory.extract(text), [(text, "fact")], text)

    def test_declaration_shaped_question_not_a_fact(self):  # residual 4
        # The ？ delimiter itself is the question mark; no interrogative
        # word is present to catch these.
        for text in ("我叫小明？", "我住在京都？", "我喜欢乌龙茶？",
                     "私の名前は小明ですか？", "My name is Ada? Really"):
            self.assertEqual(memory.extract(text), [], text)
        # A declaration before a separate question is still learned.
        self.assertEqual(memory.extract("我叫小明。你叫什么？"),
                         [("我叫小明", "fact")])


if __name__ == "__main__":
    unittest.main()

