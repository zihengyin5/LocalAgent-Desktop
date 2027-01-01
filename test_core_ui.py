import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import require_qt

import core
import design
import knowledge
import memory
import skills


class MemoryQuestionTests(unittest.TestCase):
    def test_declaration_shaped_questions_are_not_learned(self):
        for text in ("我叫什么？", "我住在哪里？", "我喜欢什么？",
                     "私の名前は何ですか", "私は何が好きですか？",
                     "My name is what?"):
            self.assertEqual(memory.extract(text), [], text)
        self.assertEqual(memory.extract("我叫小明"), [("我叫小明", "fact")])

    def test_retrieve_dedupes_near_duplicates(self):
        with tempfile.TemporaryDirectory() as folder:
            store = memory.MemoryStore(Path(folder))
            store.remember("I like darjeeling tea very much", "a")
            store.remember("I like darjeeling tea very much indeed", "b")
            store.remember("I like coffee in the morning", "c")
            results = store.retrieve("darjeeling tea coffee", k=5)
            texts = [entry["text"] for entry in results]
            self.assertEqual(len(texts), len(set(texts)))
            self.assertLessEqual(
                sum("darjeeling" in text for text in texts), 1)

    def test_ui_preferences_persist(self):
        with tempfile.TemporaryDirectory() as folder:
            store = memory.MemoryStore(Path(folder))
            self.assertIsNone(store.language)
            store.set_language("日本語")
            store.set_model("qwen2.5:7b")
            store.set_theme("light")
            reopened = memory.MemoryStore(Path(folder))
            self.assertEqual(reopened.language, "日本語")
            self.assertEqual(reopened.model, "qwen2.5:7b")
            self.assertEqual(reopened.theme, "light")
            self.assertTrue(reopened.enabled)


class KnowledgeFallbackTests(unittest.TestCase):
    def test_cjk_query_without_spaces_still_matches(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "docs"
            root.mkdir()
            (root / "a.md").write_text(
                "本地模型的选择要看显存大小，工具调用需要支持 function calling。",
                encoding="utf-8")
            (root / "b.md").write_text("今天天气晴朗，适合散步。", encoding="utf-8")
            index = knowledge.KnowledgeIndex(Path(folder) / "profile")
            index.rebuild(str(root))
            results = index.search("本地模型怎么选")
            self.assertTrue(results)
            self.assertEqual(results[0][0], "a.md")


class TrimMessagesTests(unittest.TestCase):
    def test_oldest_turns_drop_system_and_latest_survive(self):
        messages = [dict(role="system", content="sys")]
        for i in range(20):
            messages.append(dict(role="user", content=f"q{i} " + "x" * 500))
            messages.append(dict(role="assistant", content=f"a{i} " + "y" * 500))
        messages.append(dict(role="user", content="latest question"))
        trimmed = core.trim_messages(messages, budget=4000)
        self.assertEqual(trimmed[0]["content"], "sys")
        self.assertEqual(trimmed[-1]["content"], "latest question")
        self.assertIn("omitted", trimmed[1]["content"])
        self.assertLess(len(trimmed), len(messages))
        # Kept history still alternates user/assistant (no orphan replies).
        roles = [m["role"] for m in trimmed[2:-1]]
        self.assertEqual(roles, ["user", "assistant"] * (len(roles) // 2))

    def test_short_conversation_unchanged(self):
        messages = [dict(role="user", content="hi")]
        self.assertIs(core.trim_messages(messages), messages)


class CalculateTests(unittest.TestCase):
    def test_modulo_unary_plus_and_overflow_guard(self):
        self.assertEqual(core.calculate("17 % 5"), 2)
        self.assertEqual(core.calculate("+3 + -1"), 2)
        with self.assertRaises(ValueError):
            core.calculate("2**30")


class PlanParsingTests(unittest.TestCase):
    def test_step_prefixes_in_three_languages(self):
        steps = skills.parse_plan("Step 1: buy\n步骤2：回家\n手順3：寝る\n1. plain")
        self.assertEqual([s["text"] for s in steps],
                         ["buy", "回家", "寝る", "plain"])


class ThemeTests(unittest.TestCase):
    def test_palettes_cover_the_same_keys(self):
        self.assertEqual(set(design.THEMES["dark"]), set(design.THEMES["light"]))
        self.assertEqual(design.resolve_theme("light"), "light")
        self.assertEqual(design.resolve_theme("dark"), "dark")
        self.assertIn(design.resolve_theme("auto"), ("dark", "light"))

    def test_motion_env_switch(self):
        with unittest.mock.patch.dict(os.environ, LOCALAGENT_MOTION="off"):
            self.assertFalse(design.motion_enabled())
        # Explicit on wins over a cached OS reduced-motion signal
        # (Windows CI runners disable client-area animation).
        with unittest.mock.patch.object(design, "_motion", False), \
                unittest.mock.patch.dict(os.environ, LOCALAGENT_MOTION="on"):
            self.assertTrue(design.motion_enabled())


class RenderingTests(unittest.TestCase):
    def setUp(self):
        require_qt()
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])

    def test_links_strikethrough_and_task_lists(self):
        from rendering import transcript
        html = transcript([dict(role="assistant", content=(
            "[docs](https://example.com) [bad](file:///etc/passwd) "
            "https://ollama.com/download ~~gone~~\n\n- [ ] todo\n- [x] done"
        ))], {"assistant": "A"})
        self.assertIn('href="https://example.com"', html)
        self.assertIn('href="https://ollama.com/download"', html)
        self.assertNotIn('href="file:', html)
        self.assertIn("<s>gone</s>", html)
        self.assertIn("☐ todo", html)
        self.assertIn("☑ done", html)

    def test_transcript_cache_reuses_sections(self):
        from rendering import _section, transcript
        _section.cache_clear()
        messages = [dict(role="assistant", content="**hello**")]
        transcript(messages, {"assistant": "A"})
        transcript(messages, {"assistant": "A"})
        self.assertEqual(_section.cache_info().hits, 1)


if __name__ == "__main__":
    unittest.main()
