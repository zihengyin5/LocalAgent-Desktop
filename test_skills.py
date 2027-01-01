from pathlib import Path
import tempfile
import unittest

import skills


class SkillTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.skills = skills.Registry(self.path)

    def test_builtin_and_custom_prompts(self):
        for key in ("summarize", "translate", "explain", "email"):
            self.assertTrue(self.skills.prefix(key))
        self.assertEqual(self.skills.prefix(), "")
        self.skills.add("自定义", "Use bullet points")
        registry = skills.Registry(self.path)
        prefix = registry.prefix("自定义", True, "context")
        self.assertTrue(prefix.startswith("Use bullet points"))
        self.assertIn("numbered steps", prefix)
        self.assertTrue(prefix.endswith("context"))

    def test_validation_and_corruption(self):
        self.skills.add("Formal", "Be formal")
        for name, prompt in ((" formal ", "test"), ("EMAIL", "x"), ("", "A"), ("A", " "), ("B", "a"*4001)):
            with self.assertRaises(ValueError):
                self.skills.add(name, prompt)
        path = self.path / "skills.json"
        path.write_text("[]")
        registry = skills.Registry(self.path)
        with self.assertRaises(ValueError):
            registry.add("Another", "abc")
        self.assertEqual(path.read_text(), "[]")

    def test_plan_detection_and_checklist(self):
        for text in ("Plan a trip", "plan: release", "计划周末", "計画を立てる"):
            self.assertTrue(skills.wants_plan(text))
        for text in ("planet", "please plan", "planning"):
            self.assertFalse(skills.wants_plan(text))
        parsed = skills.parse_plan("Steps\n1. **Start**\n2) [x] Next\n~~~\n3. code\n~~~\n３、完了")
        self.assertEqual([s["text"] for s in parsed], ["Start", "Next", "完了"])
        self.assertFalse(any(s["done"] for s in parsed))
        self.assertEqual(skills.parse_plan("No list"), [])
        self.assertEqual(len(skills.parse_plan("1. step\n"*100)), 50)
        # Decimals and versions at line start are prose, not steps.
        self.assertEqual(
            [s["text"] for s in skills.parse_plan(
                "3.14 is pi\n1.5 hours of work\n1. real step\n2、第二步")],
            ["real step", "第二步"])
