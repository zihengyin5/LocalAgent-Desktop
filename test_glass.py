import ctypes as ct
import unittest
from unittest.mock import Mock, patch

import glass


class GlassTests(unittest.TestCase):
    def test_materials(self):
        self.assertEqual(glass.backdrop_type("acrylic"), 3)
        self.assertEqual(glass.backdrop_type("mica"), 2)

    def test_tint_byte_order(self):
        tint = glass.pack_argb(153, 16, 32, 48)
        self.assertEqual(tint, 0x99102030)
        self.assertEqual(glass.accent_tint(tint), 0x99302010)
        with self.assertRaises(ValueError):
            glass.pack_argb(256, 1, 2, 3)

    def test_mode(self):
        for override in (None, "auto", "native", "unknown"):
            for status in ("mica", "acrylic", "accent-acrylic"):
                self.assertEqual(glass.decide_mode("win32", override, status), "native")
                self.assertEqual(glass.decide_mode("linux", override, status), "painted")
            self.assertEqual(glass.decide_mode("win32", override, "unavailable: error"), "painted")
        self.assertEqual(glass.decide_mode("win32", " PAINTED ", "mica"), "painted")
        self.assertEqual(glass.decide_mode("darwin", "off", "unavailable"), "off")
        self.assertEqual(glass.decide_mode("win32", "off", "mica"), "off")

    def test_non_windows(self):
        with patch.object(glass.sys, "platform", "linux"):
            self.assertTrue(glass.apply_native_glass(1, dark=False).startswith("unavailable:"))

    def test_dwm(self):
        api = Mock()
        api.DwmExtendFrameIntoClientArea.return_value = 0
        api.DwmSetWindowAttribute.side_effect = lambda h, key, ptr, n: -1 if key == 34 else 0
        with patch.object(glass.sys, "platform", "win32"), \
                patch.object(ct, "WinDLL", create=True, return_value=api):
            self.assertEqual(glass.apply_native_glass(42, dark=True, backdrop="mica"), "mica")
        margins = api.DwmExtendFrameIntoClientArea.call_args.args[1]._obj
        self.assertEqual((margins.left, margins.right, margins.top, margins.bottom), (-1,) * 4)
        values = {key: data._obj.value for (hwnd, key, data, size), _ in
                  api.DwmSetWindowAttribute.call_args_list}
        self.assertEqual(values, {20: 1, 33: 2, 34: 0xFFFFFFFE, 38: 2})
        api.SetWindowCompositionAttribute.assert_not_called()

    def test_accent_fallback_and_failure(self):
        api = Mock()
        api.DwmExtendFrameIntoClientArea.return_value = 0
        api.DwmSetWindowAttribute.return_value = -1
        accent = api.SetWindowCompositionAttribute
        accent.return_value = 1
        with patch.object(glass.sys, "platform", "win32"), \
                patch.object(ct, "WinDLL", create=True, return_value=api):
            result = glass.apply_native_glass(42, dark=False, tint_argb=0x99123456)
            self.assertEqual(result, "accent-acrylic")
            data = accent.call_args.args[1]._obj
            policy = data.pvData.contents
            self.assertEqual((data.Attrib, data.cbData, policy.AccentState), (19, 16, 4))
            self.assertEqual(policy.GradientColor, 0x99563412)
            accent.return_value = 0
            self.assertTrue(glass.apply_native_glass(42, dark=True).startswith("unavailable:"))
            accent.side_effect = OSError("unsupported")
            self.assertTrue(glass.apply_native_glass(42, dark=True).startswith("unavailable:"))


class GlassWindowTests(unittest.TestCase):
    def setUp(self):
        import main
        from qt_test_support import isolate_profile
        isolate_profile(self, main)

    @classmethod
    def setUpClass(cls):
        from qt_test_support import require_qt
        require_qt()

    def test_resize_from_desktop_to_narrow_and_reopen_sidebar(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import main

        app = main.QApplication.instance() or main.QApplication([])
        with patch.object(main.core, "load", return_value=[[]]), \
                patch.object(main.Services, "start"), \
                patch.dict(os.environ, LOCALAGENT_GLASS="painted", LOCALAGENT_NO_BOOTSTRAP="1"):
            window = main.Window()
            self.addCleanup(window.close)
            window.lang.setCurrentText("English")
            window.metrics(dict(window.stats, vram=12, free_vram=4.4, gpu_percent=64,
                                ram=32, available=18))
            window.show()
            app.processEvents()
            self.assertTrue(window.sidebar.isVisible())
            window.resize(800, 600)
            for step, sidebar_visible in enumerate((False, True, False)):
                if step:
                    window.toggle_sidebar()
                app.processEvents()
                self.assertEqual(window.width(), 800)
                self.assertEqual(window.sidebar.isVisible(), sidebar_visible)
                for widget in [*window.cards, window.info, window.prompt, *window.buttons]:
                    self.assertTrue(widget.isVisible())
                    self.assertGreaterEqual(widget.width(), widget.minimumSizeHint().width(), f"{type(widget).__name__} {getattr(widget, 'text', lambda: '')()!r}")
            window.resize(900, 600)
            window.metrics(dict(window.stats, available=1, free_vram=1, vram=24,
                                cpu_percent=100, ram_percent=100, gpu_percent=100))
            app.processEvents()
            self.assertGreaterEqual(window.info.width(), window.info.minimumSizeHint().width())

    def test_transparent_native_root_and_painted_override(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        import design
        import glass_widgets
        import main

        app = main.QApplication.instance() or main.QApplication([])
        with patch.object(main.core, "load", return_value=[[]]), \
                patch.object(main.Services, "start"), \
                patch.object(glass_widgets, "sys", Mock(platform="win32")), \
                patch.object(glass_widgets, "apply_native_glass", return_value="acrylic") as api, \
                patch.dict(os.environ, LOCALAGENT_GLASS="auto", LOCALAGENT_NO_BOOTSTRAP="1"):
            window = main.Window()
            # Pin the dark theme: the alpha expectations below are for
            # dark glass, and the ambient theme follows the OS (light on
            # a default Windows runner, dark on Linux). Registered
            # before close so cleanups close first, then restore.
            self.addCleanup(window.apply_theme, design.THEME_NAME)
            self.addCleanup(window.close)
            window.apply_theme("dark")
            window.show()
            app.processEvents()
            api.assert_called_once_with(int(window.winId()), dark=True)
            self.assertEqual(window.centralWidget().mode, "native")
            image = window.grab().toImage()
            # Native acrylic shows through a gentle tint wash (half the
            # panel glass opacity); it must stay clearly translucent.
            self.assertIn(image.pixelColor(1, 1).alpha(), range(40, 120))
            self.assertIn(image.pixelColor(image.width() // 2, image.height() // 2).alpha(),
                          range(120, 240))

            window.hide()
            os.environ["LOCALAGENT_GLASS"] = "painted"
            window.show()
            app.processEvents()
            self.assertEqual(api.call_count, 1)
            self.assertEqual(window.centralWidget().mode, "painted")
            image = window.grab().toImage()
            self.assertEqual(image.pixelColor(1, 1).alpha(), 255)
            self.assertNotEqual(image.pixelColor(1, 1), image.pixelColor(image.width() - 2, 1))
