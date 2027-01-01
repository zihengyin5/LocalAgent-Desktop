import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import isolate_profile, require_qt
require_qt()
from PySide6.QtCore import Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QTest

import main

app = main.QApplication.instance() or main.QApplication([])


class ComposerTests(unittest.TestCase):
    def setUp(self):
        isolate_profile(self, main)
        with patch.object(main.core, "load", return_value=[[]]):
            self.window = main.Window()
        w = self.window
        self.addCleanup(w.close)
        w.save = Mock(return_value=True)
        w.request = Mock()
        w.lang.setCurrentText("English")
        self.prompt = w.prompt
        with patch.object(main.Services, "start"), patch.dict(
            os.environ, LOCALAGENT_NO_BOOTSTRAP="1", LOCALAGENT_GLASS="painted"
        ):
            w.show()
        self.prompt.setFocus()
        app.processEvents()

    def ime(self, preedit="", commit=""):
        event = QInputMethodEvent(preedit, [])
        if commit:
            event.setCommitString(commit)
        app.sendEvent(self.prompt, event)

    def test_send_keys(self):
        for key, modifier in (
            (Qt.Key_Return, Qt.NoModifier),
            (Qt.Key_Enter, Qt.KeypadModifier),
            (Qt.Key_Return, Qt.ControlModifier),
            (Qt.Key_Enter, Qt.ControlModifier | Qt.KeypadModifier),
        ):
            with self.subTest(key=key, modifier=modifier):
                w = self.window
                w.request.reset_mock()
                self.prompt.setPlainText("  question  ")
                before = len(w.messages)
                QTest.keyClick(self.prompt, key, modifier)
                w.request.assert_called_once_with(False)
                self.assertEqual(w.messages[before:], [dict(role="user", content="question")])
                self.assertEqual(self.prompt.toPlainText(), "")

    def test_shift_enter_inserts_newline_at_cursor(self):
        QTest.keyClicks(self.prompt, "ab")
        QTest.keyClick(self.prompt, Qt.Key_Left)
        QTest.keyClick(self.prompt, Qt.Key_Return, Qt.ShiftModifier)
        self.assertEqual(self.prompt.toPlainText(), "a\nb")
        self.window.request.assert_not_called()
        QTest.keyClick(self.prompt, Qt.Key_Return)
        self.assertEqual(self.window.messages[0]["content"], "a\nb")

    def test_empty_and_busy_drafts_are_untouched(self):
        w = self.window
        for text in ("", " \n\t", "next draft"):
            with patch.object(w, "worker", Mock() if text == "next draft" else None):
                self.prompt.setPlainText(text)
                for modifier in (Qt.NoModifier, Qt.ControlModifier):
                    QTest.keyClick(self.prompt, Qt.Key_Return, modifier)
                self.assertEqual(self.prompt.toPlainText(), text)
                self.assertFalse(w.sendButton.isEnabled())
        w.save.assert_not_called()
        w.request.assert_not_called()
        self.assertEqual(w.messages, [])

    def test_ime_confirm_does_not_send_existing_draft(self):
        QTest.keyClicks(self.prompt, "prefix")
        self.ime("ni")
        self.assertFalse(self.window.sendButton.isEnabled())
        for key in (Qt.Key_Return, Qt.Key_Enter):
            for modifier in (Qt.NoModifier, Qt.ControlModifier, Qt.ShiftModifier):
                QTest.keyClick(self.prompt, key, modifier)
        self.window.request.assert_not_called()
        self.assertEqual(self.prompt.toPlainText(), "prefix")
        self.ime(commit="你")
        self.assertTrue(self.window.sendButton.isEnabled())
        QTest.keyClick(self.prompt, Qt.Key_Return)
        self.assertEqual(self.window.messages[0]["content"], "prefix你")

    def test_ime_commit_before_forwarded_return(self):
        self.ime("かな")
        self.ime(commit="仮名")
        QTest.keyClick(self.prompt, Qt.Key_Return)
        self.window.request.assert_not_called()
        self.assertEqual(self.prompt.toPlainText(), "仮名")
        QTest.keyClick(self.prompt, Qt.Key_Return)
        self.window.request.assert_called_once()

    def test_preedit_and_cancel_restore_hint(self):
        hint = self.prompt.placeholderText()
        self.ime("zhong")
        self.assertEqual(self.prompt.placeholderText(), "")
        self.ime()
        self.assertEqual(self.prompt.placeholderText(), hint)

    def test_chat_switch_discards_stale_preedit(self):
        QTest.keyClicks(self.prompt, "draft")
        self.ime("zhong")
        self.window.create()
        self.assertTrue(self.prompt.placeholderText())
        self.window.history.setCurrentRow(0)
        self.assertEqual(self.prompt.toPlainText(), "draft")
        QTest.keyClick(self.prompt, Qt.Key_Return)
        self.window.request.assert_called_once()

    def test_enter_in_model_picker_does_not_send(self):
        self.prompt.setPlainText("draft")
        picker = self.window.model.lineEdit()
        picker.setFocus()
        QTest.keyClick(picker, Qt.Key_Return)
        self.window.request.assert_not_called()

    def test_localized_hints(self):
        w = self.window
        w.connection(True)
        for language in main.LANGUAGES:
            w.lang.setCurrentText(language)
            for hint in (w.prompt.placeholderText(), w.prompt.toolTip(),
                         w.sendButton.toolTip(), w.chat.placeholderText()):
                self.assertIn("Enter", hint.split("Shift+Enter")[0])
                self.assertIn("Shift+Enter", hint)
                self.assertNotIn("Ctrl+Enter", hint)

    def test_placeholder_pixels_disappear_after_one_key_and_return_on_delete(self):
        def hint_visible():
            app.processEvents()
            view = self.prompt.viewport()
            # Prefer the backing store so a forced repaint cannot hide stale pixels.
            frame = self.window.screen().grabWindow(self.window.winId())
            ratio = frame.devicePixelRatio()
            origin = view.mapTo(self.window, view.rect().topLeft())
            if frame.height() < round((origin.y() + view.height()) * ratio):
                # Some offscreen backends clip the frame at high DPI.
                frame = self.window.grab(view.rect().translated(origin))
                ratio = frame.devicePixelRatio()
                image = frame.toImage()
            else:
                image = frame.toImage().copy(
                    round(origin.x() * ratio), round(origin.y() * ratio),
                    round(view.width() * ratio), round(view.height() * ratio),
                )
            # Exclude the first glyph and caret. Count "ink" pixels far
            # from the viewport's dominant background colour: the hint's
            # muted text contrasts with the field in both themes, whereas
            # a fixed brightness threshold only works on the dark theme
            # (on light, the background itself is bright and the hint
            # text is dark).
            from collections import Counter
            pixels = [
                image.pixelColor(x, y).getRgb()[:3]
                for y in range(image.height())
                for x in range(round(50 * ratio), image.width())
            ]
            background = Counter(pixels).most_common(1)[0][0]
            ink = sum(
                sum(abs(channel - base) for channel, base in zip(pixel, background)) > 120
                for pixel in pixels
            )
            return ink > 20

        self.assertTrue(hint_visible())
        QTest.keyClick(self.prompt, Qt.Key_A)
        self.assertEqual(self.prompt.toPlainText(), "a")
        self.assertEqual(self.prompt.placeholderText(), "")
        self.assertFalse(hint_visible())
        QTest.keyClick(self.prompt, Qt.Key_Backspace)
        self.assertTrue(hint_visible())
