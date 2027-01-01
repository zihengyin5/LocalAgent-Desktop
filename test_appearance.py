import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import require_qt

import design
import memory
from design import GLASS_OPACITY, clamp_glass_opacity


class GlassOpacityLogicTests(unittest.TestCase):
    def test_clamp_bounds_and_fallback(self):
        self.assertEqual(clamp_glass_opacity(62), 62)
        self.assertEqual(clamp_glass_opacity(0), GLASS_OPACITY["minimum"])
        self.assertEqual(clamp_glass_opacity(500), GLASS_OPACITY["maximum"])
        self.assertEqual(clamp_glass_opacity(62.6), 63)
        for bad in (None, "62", True, object()):
            self.assertEqual(clamp_glass_opacity(bad), GLASS_OPACITY["default"])

    def test_setting_persists_and_clamps(self):
        with tempfile.TemporaryDirectory() as folder:
            store = memory.MemoryStore(Path(folder))
            self.assertEqual(store.glass_opacity, GLASS_OPACITY["default"])
            store.set_glass_opacity(80)
            self.assertEqual(memory.MemoryStore(Path(folder)).glass_opacity, 80)
            store.set_glass_opacity(1000)
            self.assertEqual(memory.MemoryStore(Path(folder)).glass_opacity,
                             GLASS_OPACITY["maximum"])
            # Existing settings survive alongside the new key.
            self.assertTrue(memory.MemoryStore(Path(folder)).enabled)


class GlassPanelTests(unittest.TestCase):
    def setUp(self):
        require_qt()
        import main
        self.main = main
        self.app = main.QApplication.instance() or main.QApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        profile = patch.object(main, "STORE", Path(tmp.name) / "chat.json")
        profile.start()
        self.addCleanup(profile.stop)

    def test_catalog_is_glass_and_settings_slider_persists(self):
        main = self.main
        window = main.Window()
        self.addCleanup(window.close)
        self.assertEqual(window.settingsButton.text(), window.words["settings"])

        catalog = main.ModelCatalogPanel(window, [], window.stats)
        self.addCleanup(catalog.close)
        self.assertTrue(catalog.testAttribute(main.Qt.WA_TranslucentBackground))
        self.assertEqual(catalog.objectName(), "glassPanel")
        self.assertEqual(catalog.backdrop.tint, GLASS_OPACITY["default"])
        self.assertTrue(catalog.backdrop.rounded)
        self.assertGreater(catalog.entries.count(), 0)

        settings = main.SettingsPanel(window)
        self.addCleanup(settings.close)
        self.assertEqual(settings.slider.value(), GLASS_OPACITY["default"])
        settings.slider.setValue(85)
        self.app.processEvents()
        self.assertEqual(settings.value.text(), "85%")
        self.assertEqual(settings.backdrop.tint, 85)
        self.assertEqual(window.centralWidget().tint, round(85 * .5))
        settings.save_opacity()
        self.assertEqual(window.memory.glass_opacity, 85)

        # A reopened catalog picks up the saved opacity.
        catalog2 = main.ModelCatalogPanel(window, [], window.stats)
        self.addCleanup(catalog2.close)
        self.assertEqual(catalog2.backdrop.tint, 85)

        settings.reset_opacity()
        self.assertEqual(window.memory.glass_opacity, GLASS_OPACITY["default"])

    def test_settings_labels_in_all_languages(self):
        from panels import labels
        for language in ("English", "中文", "日本語"):
            words = labels(language)
            for key in ("settings", "glass_opacity", "glass_opacity_hint", "glass_reset"):
                self.assertTrue(words[key], (language, key))


class SetThemeLogicTests(unittest.TestCase):
    """design.set_theme mutates the shared containers in place, so modules
    that imported THEME/METRICS/LIGHTS earlier see the new palette."""

    def setUp(self):
        self.original = design.THEME_NAME
        self.addCleanup(design.set_theme, self.original)

    def test_shared_containers_keep_identity_and_change_values(self):
        theme, metrics, lights = design.THEME, design.METRICS, design.LIGHTS
        other = "light" if self.original == "dark" else "dark"
        self.assertEqual(design.set_theme(other), other)
        self.assertIs(design.THEME, theme)
        self.assertIs(design.METRICS, metrics)
        self.assertIs(design.LIGHTS, lights)
        self.assertEqual(design.THEME_NAME, other)
        self.assertEqual(dict(design.THEME), design.THEMES[other])
        self.assertEqual(design.METRICS[0],
                         {"dark": "#81e6cf", "light": "#0b7a63"}[other])
        self.assertEqual(design.LIGHTS[0][-1],
                         {"dark": "#235761", "light": "#bfe3da"}[other])

    def test_auto_resolves_against_system_at_call_time(self):
        with patch.object(design, "_system_theme", return_value="light"):
            self.assertEqual(design.set_theme("auto"), "light")
        with patch.object(design, "_system_theme", return_value="dark"):
            self.assertEqual(design.set_theme("auto"), "dark")
        # An explicit choice wins over the system (and the env override).
        with patch.object(design, "_system_theme", return_value="dark"):
            self.assertEqual(design.set_theme("light"), "light")


class LiveThemeSwitchTests(unittest.TestCase):
    """Switching the theme setting restyles the running window: no restart,
    including artifacts frozen at construction (stylesheet, icons, rings,
    chat HTML, backdrop caches, native/highlighter theme names)."""

    def setUp(self):
        require_qt()
        import glass_widgets
        import main
        import rendering
        self.main, self.glass, self.rendering = main, glass_widgets, rendering
        self.app = main.QApplication.instance() or main.QApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        profile = patch.object(main, "STORE", Path(tmp.name) / "chat.json")
        profile.start()
        self.addCleanup(profile.stop)
        self.original = design.THEME_NAME
        self.window = main.Window()
        self.addCleanup(self.window.close)
        # The palette is process-global: always hand it back as found.
        self.addCleanup(self.window.apply_theme, self.original)
        self.window.apply_theme("dark")

    @staticmethod
    def icon_image(icon):
        return icon.pixmap(18, 18).toImage()

    def test_switch_rebuilds_frozen_artifacts_and_round_trips(self):
        window, main = self.window, self.main
        window.messages = [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "```py\nx = 1\n```"},
        ]
        window.render(refresh_history=True)
        button_icon = self.icon_image(window.buttons[0].icon())
        brand = window.brandMark.pixmap().toImage()
        history_icon = self.icon_image(window.history.item(0).icon())
        panel = main.SettingsPanel(window)
        self.addCleanup(panel.close)
        window.centralWidget()._background = object()
        panel.backdrop._background = object()

        self.assertEqual(window.apply_theme("light"), "light")
        self.app.processEvents()

        light, dark = design.THEMES["light"], design.THEMES["dark"]
        self.assertEqual(window._theme_name, "light")
        self.assertIn(light["surface"], window.styleSheet())
        self.assertNotIn(dark["surface"], window.styleSheet())
        self.assertIn(light["text"], main.STYLE)
        self.assertIs(self.glass.THEME, design.THEME)
        self.assertIs(self.glass.LIGHTS, design.LIGHTS)
        self.assertEqual(self.glass.THEME_NAME, "light")
        self.assertEqual(self.rendering.THEME_NAME, "light")
        self.assertEqual(design.LIGHTS[0][-1], "#bfe3da")
        self.assertEqual(window.rings[0].color.name(), "#0b7a63")
        self.assertNotEqual(button_icon, self.icon_image(window.buttons[0].icon()))
        self.assertNotEqual(brand, window.brandMark.pixmap().toImage())
        self.assertNotEqual(history_icon,
                            self.icon_image(window.history.item(0).icon()))
        document_css = window.chat.document().defaultStyleSheet()
        self.assertIn(light["code_bg"], document_css)
        self.assertNotIn(dark["code_bg"], document_css)
        html = window.chat.document().toHtml()
        self.assertIn(light["assistant"], html)
        self.assertNotIn(dark["assistant"], html)
        self.assertNotIn("#f8f8f2", html)  # Monokai foreground is gone.
        self.assertIsNone(window.centralWidget()._background)
        self.assertIsNone(panel.backdrop._background)

        self.assertEqual(window.apply_theme("dark"), "dark")
        self.assertIn(dark["surface"], window.styleSheet())
        self.assertIn(dark["assistant"], window.chat.document().toHtml())
        self.assertEqual(window.rings[0].color.name(), "#81e6cf")
        self.assertEqual(self.glass.THEME_NAME, "dark")
        self.assertEqual(self.rendering.THEME_NAME, "dark")

    def test_settings_panel_applies_immediately_and_persists(self):
        window = self.window
        panel = self.main.SettingsPanel(window)
        self.addCleanup(panel.close)
        hints = [label.text() for label in panel.findChildren(self.main.QLabel)]
        self.assertIn(panel.words["theme_hint"], hints)
        panel.theme.setCurrentIndex(panel.theme.findData("light"))
        self.app.processEvents()
        self.assertEqual(window.memory.theme, "light")
        self.assertEqual(window._theme_name, "light")
        self.assertIn(design.THEMES["light"]["surface"], window.styleSheet())
        panel.theme.setCurrentIndex(panel.theme.findData("dark"))
        self.app.processEvents()
        self.assertEqual(window.memory.theme, "dark")
        self.assertEqual(window._theme_name, "dark")

    def test_theme_hint_no_longer_promises_next_launch(self):
        from panels import labels
        for language in ("English", "中文", "日本語"):
            hint = labels(language)["theme_hint"]
            self.assertTrue(hint, language)
            for stale in ("next launch", "下次", "次回"):
                self.assertNotIn(stale, hint, language)

    def test_failed_persist_reverts_picker_without_switching(self):
        window = self.window
        panel = self.main.SettingsPanel(window)
        self.addCleanup(panel.close)
        before = panel.theme.currentData()
        with patch.object(window.memory, "set_theme",
                          side_effect=OSError("disk full")):
            panel.theme.setCurrentIndex(panel.theme.findData("light"))
            self.app.processEvents()
        self.assertEqual(panel.theme.currentData(), before)
        self.assertEqual(window._theme_name, "dark")
        self.assertIn(design.THEMES["dark"]["surface"], window.styleSheet())
        self.assertIn("disk full", panel.notice.text())

    def test_auto_and_same_theme_switches(self):
        window = self.window
        with patch.object(design, "_system_theme", return_value="light"):
            self.assertEqual(window.apply_theme("auto"), "light")
        self.assertEqual(window._theme_name, "light")
        with patch.object(window, "render") as render:
            self.assertEqual(window.apply_theme("light"), "light")
            render.assert_not_called()

    def test_in_flight_stream_text_survives_switch(self):
        window = self.window
        window.messages = [{"role": "user", "content": "hi"}]
        window.render(refresh_history=True)
        window.chat.append_stream("partial answer")
        window.apply_theme("light")
        self.app.processEvents()
        self.assertIn("partial answer", window.chat.toPlainText())
        self.assertIn(design.THEMES["light"]["user"],
                      window.chat.document().toHtml())


if __name__ == "__main__":
    unittest.main()
