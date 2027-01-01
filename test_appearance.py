import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import require_qt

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


if __name__ == "__main__":
    unittest.main()
