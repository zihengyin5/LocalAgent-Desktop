"""Accessibility locks: WCAG contrast pairs and accessible names.

Contrast uses the opaque theme bases (glass composites over unknown
backdrops, so translucent surfaces cannot be locked directly).
Normal text must reach 4.5:1; large/UI-component pairs 3:1.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import require_qt

import design

TEXT_PAIRS = [
    ("text", "window"), ("text", "surface"), ("text", "chat"),
    ("text", "selected"), ("text", "hover"),
    ("muted", "window"), ("muted", "surface"), ("muted", "chat"),
    ("muted", "selected"),
    ("accent", "window"), ("accent_hover", "window"),
    ("ink", "accent"), ("ink", "accent_hover"), ("ink", "accent_pressed"),
    ("warning", "window"), ("error", "window"), ("success", "window"),
    ("busy", "window"), ("danger", "danger_bg"),
    ("disabled_text", "disabled_bg"),
    ("code_text", "code_bg"),
    ("user", "chat"), ("assistant", "chat"), ("tool", "chat"),
]
UI_PAIRS = [("border_strong", "window"), ("border_strong", "surface")]


class ContrastTests(unittest.TestCase):
    def test_contrast_ratio_math(self):
        self.assertAlmostEqual(design.contrast_ratio("#000000", "#ffffff"), 21.0)
        self.assertAlmostEqual(design.contrast_ratio("#ffffff", "#ffffff"), 1.0)
        self.assertAlmostEqual(
            design.contrast_ratio("#123456", "#fedcba"),
            design.contrast_ratio("#fedcba", "#123456"))

    def test_text_pairs_meet_wcag_aa_in_both_themes(self):
        for theme_name, theme in design.THEMES.items():
            for foreground, background in TEXT_PAIRS:
                with self.subTest(theme=theme_name, pair=(foreground, background)):
                    self.assertGreaterEqual(
                        design.contrast_ratio(theme[foreground], theme[background]),
                        4.5)

    def test_ui_component_pairs_meet_wcag_non_text(self):
        for theme_name, theme in design.THEMES.items():
            for foreground, background in UI_PAIRS:
                with self.subTest(theme=theme_name, pair=(foreground, background)):
                    self.assertGreaterEqual(
                        design.contrast_ratio(theme[foreground], theme[background]),
                        3.0)


class AccessibleNameTests(unittest.TestCase):
    def test_main_window_controls_have_accessible_names_all_languages(self):
        require_qt()
        import main
        from PySide6.QtWidgets import QWidget
        app = main.QApplication.instance() or main.QApplication([])
        self.assertIsNotNone(app)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        kinds = ("GlassButton", "GlassComboBox", "GlassCheckBox", "QLineEdit",
                 "Composer", "SmoothListWidget", "QProgressBar", "Conversation")
        with patch.object(main, "STORE", Path(tmp.name) / "chat.json"), \
                patch.object(main.Services, "start"):
            window = main.Window()
            self.addCleanup(window.close)
            for language in main.LANGUAGES:
                window.lang.setCurrentText(language)
                missing = [
                    f"{type(widget).__name__}#{widget.objectName()}"
                    for widget in window.findChildren(QWidget)
                    if type(widget).__name__ in kinds
                    and not widget.accessibleName()
                ]
                self.assertEqual(missing, [], f"{language}: {missing}")


if __name__ == "__main__":
    unittest.main()
