import json
import unittest

import core


CHAT = [
    {"role": "user", "content": "帮我总结这份季度报告"},
    {"role": "assistant", "content": "Revenue grew 12%.\nDetails inside.",
     "tool_calls": [{"name": "calculate", "arguments": {"expression": "1+1"}}]},
    {"role": "tool", "content": "tool output", "tool_name": "calculate"},
]


class ChatLibraryTests(unittest.TestCase):
    def test_conversation_defaults_and_legacy_state_valid(self):
        state = core.conversation()
        self.assertFalse(state["pinned"] or state["archived"] or state["favorite"])
        self.assertTrue(core.valid_state(state))
        legacy = {"id": "abc", "plan": []}
        self.assertTrue(core.valid_state(legacy))
        bad = dict(state, pinned="yes")
        self.assertFalse(core.valid_state(bad))
        bad_title = dict(state, title="x" * 300)
        self.assertFalse(core.valid_state(bad_title))

    def test_full_text_search_cjk_and_case(self):
        state = core.conversation()
        self.assertTrue(core.chat_matches(CHAT, state, "季度"))
        self.assertTrue(core.chat_matches(CHAT, state, "REVENUE"))
        self.assertFalse(core.chat_matches(CHAT, state, "不存在的词"))

    def test_archived_hidden_until_search(self):
        state = dict(core.conversation(), archived=True)
        self.assertFalse(core.chat_matches(CHAT, state, ""))
        self.assertTrue(core.chat_matches(CHAT, state, "季度"))

    def test_title_override(self):
        state = dict(core.conversation(), title="  我的标题  ")
        self.assertEqual(core.chat_title(CHAT, state), "我的标题")
        self.assertTrue(core.chat_matches(CHAT, state, "我的标题"))

    def test_export_formats_strip_internal_metadata(self):
        md = core.export_chat(CHAT, "md", "季度")
        self.assertIn("# 季度", md)
        self.assertIn("## user", md)
        self.assertNotIn("tool_calls", md)
        txt = core.export_chat(CHAT, "txt", "季度")
        self.assertIn("assistant: Revenue grew", txt)
        data = json.loads(core.export_chat(CHAT, "json", "季度"))
        self.assertEqual(data["title"], "季度")
        self.assertEqual(len(data["messages"]), 3)
        self.assertNotIn("tool_calls", data["messages"][1])
        with self.assertRaises(ValueError):
            core.export_chat(CHAT, "pdf", "季度")

    def test_export_filename_sanitised(self):
        self.assertEqual(core.export_filename('a/b:c*d?e"f<g>h|i\\j', "txt"),
                         "a-b-c-d-e-f-g-h-i-j.txt")
        self.assertEqual(core.export_filename("...", "md"), "localagent-chat.md")
        self.assertLessEqual(len(core.export_filename("x" * 300, "json")), 85)


if __name__ == "__main__":
    unittest.main()
