import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qt_test_support import require_qt


class MotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        require_qt()
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_wheel_notches_accumulate_into_one_glide(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtWidgets import QAbstractItemView
        from glass_widgets import SmoothListWidget

        # Force motion on: the ambient setting follows the OS, and
        # Windows runners disable client-area animation, which would
        # route wheel events to Qt's default handler instead of the
        # glide under test.
        patcher = patch.dict(os.environ, LOCALAGENT_MOTION="on")
        patcher.start()
        self.addCleanup(patcher.stop)
        view = SmoothListWidget()
        self.addCleanup(view.close)
        view.resize(420, 240)
        view.addItems([f"model-{i}" for i in range(80)])
        view.show()
        self.app.processEvents()
        self.assertEqual(view.verticalScrollMode(), QAbstractItemView.ScrollPerPixel)

        def notch():
            event = QWheelEvent(
                QPointF(100, 100), QPointF(100, 100), QPoint(0, 0),
                QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                Qt.ScrollUpdate, False)
            view.wheelEvent(event)
            self.assertTrue(event.isAccepted())

        notch()
        first = view._scroll_target
        notch()
        self.assertGreater(first, 0)
        self.assertEqual(view._scroll_target, first * 2)
        self.assertEqual(view._scroll_animation.endValue(), first * 2)
        view._stop_smooth_scroll()
        self.assertEqual(view._scroll_target, view.verticalScrollBar().value())

    def test_model_card_delegate_paints_structured_row(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QListWidgetItem
        from glass_widgets import MODEL_CARD_ROLE, ModelCardDelegate, SmoothListWidget

        view = SmoothListWidget()
        self.addCleanup(view.close)
        view.resize(560, 180)
        view.setItemDelegate(ModelCardDelegate(view))
        item = QListWidgetItem("gpt-oss:20b")
        item.setData(MODEL_CARD_ROLE, {
            "tag": "gpt-oss:20b", "size": "≈14 GiB",
            "meta": "推理  ·  通用  ·  工具", "fit": "本机可跑",
            "fit_key": "fits",
        })
        view.addItem(item)
        view.setCurrentRow(0)
        view.show()
        self.app.processEvents()
        self.assertEqual(view.sizeHintForRow(0), 60)
        image = view.viewport().grab().toImage()
        self.assertFalse(image.isNull())
        self.assertGreater(image.width(), 0)

    def test_combo_popup_uses_smooth_pixel_view(self):
        from PySide6.QtWidgets import QAbstractItemView
        from glass_widgets import GlassComboBox, SmoothListView

        combo = GlassComboBox()
        self.addCleanup(combo.close)
        combo.addItems([f"qwen2.5:{i}b" for i in range(20)])
        self.assertIsInstance(combo.view(), SmoothListView)
        self.assertEqual(combo.view().verticalScrollMode(),
                         QAbstractItemView.ScrollPerPixel)
        self.assertEqual(combo.maxVisibleItems(), 12)


if __name__ == "__main__":
    unittest.main()
