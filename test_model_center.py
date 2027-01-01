import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import design
import memory
import model_center

CATALOG = (
    ("qwen2.5:0.5b", 0.4, 1.0, "general", ("tools",)),
    ("qwen2.5:7b", 4.7, 6.5, "general", ("tools",)),
    ("qwen2.5:32b", 20.0, 24.0, "general", ("tools",)),
    ("qwen2.5-coder:7b", 4.7, 6.5, "code", ("code", "tools")),
    ("qwen2.5vl:7b", 6.0, 8.0, "vision", ("vision",)),
    ("deepseek-r1:7b", 4.7, 6.5, "reasoning", ("reasoning",)),
    ("nomic-embed-text", 0.3, 0.8, "embedding", ("embedding",)),
)
INSTALLED = [entry[0] for entry in CATALOG]


class LowPerformanceTests(unittest.TestCase):
    def tearDown(self):
        design.set_low_performance(False)

    def test_effects_degrade_and_restore(self):
        on = design.low_performance_effects(True)
        self.assertEqual(on["glass"], "off")
        self.assertFalse(on["motion"])
        self.assertFalse(on["shadow"])
        self.assertGreater(on["stream_ms"], design.MOTION["stream"])
        off = design.low_performance_effects(False)
        self.assertEqual(off["glass"], "auto")
        self.assertTrue(off["shadow"])
        self.assertEqual(off["stream_ms"], design.MOTION["stream"])

    def test_switch_forces_solid_and_no_motion(self):
        self.assertTrue(design.set_low_performance(True))
        self.assertTrue(design.low_performance())
        self.assertFalse(design.motion_enabled())
        # Low-performance wins over every glass override.
        for override in ("auto", "painted", "off", "native", None):
            self.assertEqual(design.glass_mode_for(True, override), "off")
        self.assertEqual(design.glass_mode_for(False, "painted"), "painted")
        self.assertEqual(design.glass_mode_for(False, "off"), "off")
        self.assertIsNone(design.glass_mode_for(False, "auto"))
        design.set_low_performance(False)
        self.assertFalse(design.low_performance())
        # Only a real True enables it; truthy junk fails closed to off.
        self.assertFalse(design.set_low_performance("yes"))

    def test_settings_persist_default_off(self):
        with tempfile.TemporaryDirectory() as folder:
            store = memory.MemoryStore(Path(folder))
            self.assertFalse(store.low_performance)
            self.assertFalse(store.routing_suggestions)
            store.set_low_performance(True)
            store.set_routing_suggestions(True)
            again = memory.MemoryStore(Path(folder))
            self.assertTrue(again.low_performance)
            self.assertTrue(again.routing_suggestions)
            again.set_low_performance(False)
            self.assertFalse(memory.MemoryStore(Path(folder)).low_performance)

    def test_bad_settings_value_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "settings.json").write_text(
                '{"memory_enabled": true, "low_performance": "yes"}',
                encoding="utf-8")
            store = memory.MemoryStore(Path(folder))
            self.assertTrue(store.settings.error)
            self.assertFalse(store.low_performance)
            self.assertFalse(store.routing_suggestions)


class OnboardingTests(unittest.TestCase):
    def test_unknown_never_reads_as_ready(self):
        self.assertEqual(model_center.onboarding_state(None, None), "checking")
        self.assertEqual(model_center.onboarding_state(True, None), "checking")
        self.assertEqual(model_center.onboarding_state(False, True), "offline")
        self.assertEqual(model_center.onboarding_state(False, None), "offline")
        self.assertEqual(model_center.onboarding_state(True, False), "no_model")
        self.assertEqual(model_center.onboarding_state(True, True), "ready")


class RoutingTests(unittest.TestCase):
    def suggest(self, text, current="qwen2.5:7b", installed=INSTALLED,
                budget=16.0):
        return model_center.suggest_route(
            text, current, installed, CATALOG, budget)

    def test_classify_task_trilingual(self):
        self.assertEqual(model_center.classify_task("fix this python code"), "code")
        self.assertEqual(model_center.classify_task("帮我看这张图片"), "vision")
        self.assertEqual(model_center.classify_task("このコードのバグ"), "code")
        self.assertEqual(model_center.classify_task("证明这个定理"), "reasoning")
        self.assertEqual(model_center.classify_task("hello there"), "general")
        self.assertEqual(model_center.classify_task(""), "general")

    def test_code_prompt_suggests_installed_coder(self):
        result = self.suggest("debug this function, it throws a bug")
        self.assertEqual(result["model"], "qwen2.5-coder:7b")
        self.assertEqual(result["reason"], "code")

    def test_no_suggestion_when_current_already_fits(self):
        self.assertIsNone(self.suggest("hello, how are you?"))
        self.assertIsNone(self.suggest(
            "debug this code", current="qwen2.5-coder:7b"))

    def test_never_suggests_uninstalled_or_embedding_or_cloud(self):
        installed = ["qwen2.5:7b", "nomic-embed-text"]
        self.assertIsNone(self.suggest("describe this image",
                                       installed=installed))
        # Only embedding + current installed: nothing to suggest.
        self.assertIsNone(self.suggest("hello", installed=installed))

    def test_current_too_big_suggests_fitting_model(self):
        result = self.suggest("hello", current="qwen2.5:32b", budget=16.0)
        self.assertIsNotNone(result)
        self.assertEqual(result["reason"], "fit")
        need = {e[0]: e[2] for e in CATALOG}[result["model"]]
        self.assertLessEqual(need, 16.0)

    def test_long_and_short_prompt_suggestions(self):
        long_text = "word " * 500
        result = self.suggest(long_text, current="qwen2.5:0.5b")
        self.assertEqual(result["reason"], "long")
        result = self.suggest("hi", current="qwen2.5:32b", budget=32.0)
        self.assertEqual(result["reason"], "short")

    def test_unknown_custom_current_only_second_guessed_for_tasks(self):
        self.assertIsNone(self.suggest("hello", current="my-custom:latest"))
        result = self.suggest("look at this photo",
                              current="my-custom:latest")
        self.assertEqual(result["model"], "qwen2.5vl:7b")

    def test_bad_inputs_suggest_nothing(self):
        self.assertIsNone(self.suggest(""))
        self.assertIsNone(model_center.suggest_route(
            "hello", "qwen2.5:7b", INSTALLED, CATALOG, 0))
        self.assertIsNone(model_center.suggest_route(
            "hello", "qwen2.5:7b", [], CATALOG, 16.0))


class CompareTests(unittest.TestCase):
    def test_validate_compare_requires_two_distinct_installed(self):
        self.assertEqual(
            model_center.validate_compare(
                ["qwen2.5:7b", "qwen2.5-coder:7b"], INSTALLED),
            ("qwen2.5:7b", "qwen2.5-coder:7b"))
        for bad in (["qwen2.5:7b"], ["qwen2.5:7b", "qwen2.5:7b"],
                    ["qwen2.5:7b", "not-installed:7b"], [], None,
                    ["qwen2.5:7b", ""]):
            with self.assertRaises(ValueError):
                model_center.validate_compare(bad, INSTALLED)

    def test_compare_rows_normalise_outcomes(self):
        rows = model_center.compare_rows([
            {"model": "a", "status": "ok", "text": "hello", "elapsed": 1.26},
            {"model": "b", "status": "error", "error": "boom" * 200,
             "elapsed": -1},
            {"model": "c", "status": "cancelled", "text": "must not show"},
            {"model": "d", "status": "weird"},
            "junk",
        ])
        self.assertEqual([row["status"] for row in rows],
                         ["ok", "error", "cancelled", "error"])
        self.assertEqual(rows[0]["text"], "hello")
        self.assertEqual(rows[0]["chars"], 5)
        self.assertEqual(rows[0]["elapsed"], 1.3)
        self.assertEqual(len(rows[1]["error"]), 400)
        self.assertIsNone(rows[1]["elapsed"])
        self.assertEqual(rows[2]["text"], "")

    def test_compare_rows_cap_text(self):
        rows = model_center.compare_rows([
            {"model": "a", "status": "ok",
             "text": "x" * (model_center.COMPARE_TEXT_LIMIT + 5)}])
        self.assertEqual(len(rows[0]["text"]),
                         model_center.COMPARE_TEXT_LIMIT)


class ComparePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qt_test_support import require_qt
        require_qt()
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_panel_needs_two_models_and_keeps_manual_selection(self):
        from PySide6.QtWidgets import QWidget
        import panels

        with tempfile.TemporaryDirectory() as folder:
            window = QWidget()
            self.addCleanup(window.close)
            window.words = panels.labels("English")
            window.memory = memory.MemoryStore(Path(folder))
            window.installed_models = ["qwen2.5:7b"]
            panel = panels.ComparePanel(window, window.installed_models)
            self.addCleanup(panel.close)
            self.assertFalse(panel.run_button.isEnabled())
            self.assertIn("two", panel.notice.text())
            panel2 = panels.ComparePanel(
                window, ["qwen2.5:7b", "qwen2.5-coder:7b",
                         "nomic-embed-text"])
            self.addCleanup(panel2.close)
            # Embedding model is not offered as a chat candidate.
            offered = [panel2.pickers[0].itemText(i)
                       for i in range(panel2.pickers[0].count())]
            self.assertEqual(offered, ["qwen2.5:7b", "qwen2.5-coder:7b"])
            panel2.prompt.setPlainText("hello")
            self.assertTrue(panel2.run_button.isEnabled())


if __name__ == "__main__":
    unittest.main()
