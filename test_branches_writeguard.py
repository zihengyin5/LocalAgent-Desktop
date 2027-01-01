"""P0 batch 6: branch edit/regenerate, guarded export writes, and
the honest absence of terminal / file-write tools."""
import json
import os
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from qt_test_support import require_qt
require_qt()

import branches
import core
import main
import tools as toolreg
import writeguard

app = main.QApplication.instance() or main.QApplication([])


def chat(*pairs):
    messages = []
    for user, assistant in pairs:
        messages.append({"role": "user", "content": user})
        if assistant is not None:
            messages.append({"role": "assistant", "content": assistant})
    return messages


def texts(messages):
    return [(m["role"], m["content"]) for m in messages]


class BranchLogicTests(unittest.TestCase):
    def test_edit_preserves_old_branch_and_syncs_new_reply(self):
        messages = chat(("u1", "a1"), ("u2", "a2"))
        state = core.conversation()
        branches.edit_user(messages, state, 2, "u2 edited")
        self.assertEqual(texts(messages),
                         [("user", "u1"), ("assistant", "a1"),
                          ("user", "u2 edited")])
        messages.append({"role": "assistant", "content": "a2 edited"})
        info = branches.points_info(state)
        self.assertEqual([(i["at"], i["active"], i["count"]) for i in info],
                         [(2, 1, 2)])
        branches.switch(messages, state, info[0]["path"], delta=-1)
        self.assertEqual(texts(messages),
                         texts(chat(("u1", "a1"), ("u2", "a2"))))
        branches.switch(messages, state, info[0]["path"], delta=1)
        self.assertEqual(messages[-1]["content"], "a2 edited")
        self.assertEqual(messages[2]["content"], "u2 edited")

    def test_regenerate_keeps_old_answer_switchable(self):
        messages = chat(("u1", "a1"))
        state = core.conversation()
        branches.regenerate(messages, state, 1)
        self.assertEqual(texts(messages), [("user", "u1")])
        messages.append({"role": "assistant", "content": "a1 new"})
        path = branches.points_info(state)[0]["path"]
        branches.switch(messages, state, path, index=0)
        self.assertEqual(messages[-1]["content"], "a1")
        branches.switch(messages, state, path, index=1)
        self.assertEqual(messages[-1]["content"], "a1 new")

    def test_nested_branches_survive_outer_switch(self):
        messages = chat(("u1", "a1"))
        state = core.conversation()
        branches.edit_user(messages, state, 0, "u1 edited")
        messages.append({"role": "assistant", "content": "a1 edited"})
        branches.regenerate(messages, state, 1)
        messages.append({"role": "assistant", "content": "a1 again"})
        info = branches.points_info(state)
        self.assertEqual([i["at"] for i in info], [0, 1])
        branches.switch(messages, state, info[1]["path"], delta=-1)
        self.assertEqual(messages[-1]["content"], "a1 edited")
        branches.switch(messages, state, info[0]["path"], delta=-1)
        self.assertEqual(texts(messages), texts(chat(("u1", "a1"))))
        branches.switch(messages, state, info[0]["path"], delta=1)
        self.assertEqual(texts(messages),
                         [("user", "u1 edited"),
                          ("assistant", "a1 edited")])

    def test_earlier_edit_captures_later_branch_point(self):
        messages = chat(("u1", "a1"), ("u2", "a2"))
        state = core.conversation()
        branches.edit_user(messages, state, 2, "u2 edited")
        messages.append({"role": "assistant", "content": "a2 edited"})
        branches.edit_user(messages, state, 0, "u1 edited")
        messages.append({"role": "assistant", "content": "a1 edited"})
        outer = branches.points_info(state)[0]
        branches.switch(messages, state, outer["path"], delta=-1)
        self.assertEqual(messages[2]["content"], "u2 edited")
        inner = [i for i in branches.points_info(state) if i["at"] == 2]
        self.assertEqual(len(inner), 1)
        branches.switch(messages, state, inner[0]["path"], delta=-1)
        self.assertEqual(texts(messages),
                         texts(chat(("u1", "a1"), ("u2", "a2"))))

    def test_failed_turn_truncation_keeps_edited_variant(self):
        messages = chat(("u1", "a1"))
        state = core.conversation()
        branches.edit_user(messages, state, 0, "u1 edited")
        messages.pop()  # failure path returns the question to the draft
        path = branches.points_info(state)[0]["path"]
        branches.switch(messages, state, path, delta=-1)
        self.assertEqual(texts(messages), texts(chat(("u1", "a1"))))
        branches.switch(messages, state, path, delta=1)
        self.assertEqual(texts(messages), [("user", "u1 edited")])

    def test_edit_carries_attachment_flags(self):
        messages = [{"role": "user", "content": "draft",
                     "attachment": True, "no_memory": True}]
        state = core.conversation()
        branches.edit_user(messages, state, 0, "draft edited")
        self.assertTrue(messages[0]["attachment"])
        self.assertTrue(messages[0]["no_memory"])

    def test_invalid_operations_and_variant_cap(self):
        messages = chat(("u1", "a1"))
        state = core.conversation()
        with self.assertRaises(branches.BranchError):
            branches.edit_user(messages, state, 1, "nope")
        with self.assertRaises(branches.BranchError):
            branches.edit_user(messages, state, 0, "   ")
        with self.assertRaises(branches.BranchError):
            branches.regenerate(messages, state, 0)
        with self.assertRaises(branches.BranchError):
            branches.regenerate(
                [{"role": "assistant", "content": "hi"}],
                core.conversation(), 0)
        with self.assertRaises(branches.BranchError):
            branches.switch(messages, state, (9,), delta=1)
        for number in range(branches.MAX_VARIANTS - 1):
            branches.edit_user(messages, state, 0, f"u1 v{number}")
        with self.assertRaises(branches.BranchError):
            branches.edit_user(messages, state, 0, "one too many")

    def test_validation_and_legacy_compatibility(self):
        self.assertTrue(branches.valid_branches([]))
        self.assertTrue(core.valid_state({"id": "abc", "plan": []}))
        bad = dict(core.conversation(), branches=[{"at": 0, "active": 5,
                    "variants": [{"messages": []}, {"messages": []}]}])
        self.assertFalse(core.valid_state(bad))
        unsorted = [{"at": 2, "active": 0,
                     "variants": [{"messages": []}, {"messages": []}]},
                    {"at": 1, "active": 0,
                     "variants": [{"messages": []}, {"messages": []}]}]
        self.assertFalse(branches.valid_branches(unsorted))

    def test_load_drops_malformed_branches_keeps_chat(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.json"
            state = dict(core.conversation(), branches=[{"at": "x"}])
            path.write_text(json.dumps(
                {"chats": [chat(("u1", "a1"))], "states": [state]}),
                encoding="utf8")
            states = []
            chats = core.load(path, states)
            self.assertEqual(chats[0][0]["content"], "u1")
            self.assertNotIn("branches", states[0])

    def test_load_sanitizes_preserved_tool_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "chat.json"
            preserved = {"role": "assistant", "content": "",
                         "tool_calls": [{"function": {
                             "name": "calculate",
                             "arguments": {"auth": "hunter2"}}}]}
            state = dict(core.conversation(), branches=[{
                "at": 1, "active": 1, "variants": [
                    {"messages": [preserved], "branches": []},
                    {"messages": [{"role": "assistant",
                                   "content": "a1"}], "branches": []}]}])
            path.write_text(json.dumps(
                {"chats": [chat(("u1", "a1"))], "states": [state]}),
                encoding="utf8")
            states = []
            core.load(path, states)
            call = states[0]["branches"][0]["variants"][0][
                "messages"][0]["tool_calls"][0]
            self.assertEqual(call["function"]["arguments"],
                             {"redacted": True})

    def test_search_covers_preserved_variants(self):
        messages = chat(("u1", "needle answer"))
        state = core.conversation()
        branches.regenerate(messages, state, 1)
        messages.append({"role": "assistant", "content": "other"})
        self.assertTrue(core.chat_matches(messages, state, "needle"))


class WriteGuardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_preview_variants(self):
        new = writeguard.preview(None, "a\nb\n")
        self.assertFalse(new["exists"])
        self.assertEqual(new["added"], 2)
        same = writeguard.preview(b"a\n", "a\n")
        self.assertTrue(same["identical"])
        binary = writeguard.preview(b"\x00\x01", "a\n")
        self.assertTrue(binary["binary"])
        diff = writeguard.preview(b"a\nb\nc\n", "a\nB\nc\nd\n")
        self.assertEqual((diff["added"], diff["removed"]), (2, 1))
        self.assertIn("+B", diff["diff"])
        big = writeguard.preview(None, "x", old_size=10 ** 7)
        self.assertTrue(big["exists"])
        self.assertEqual(big["old_bytes"], 10 ** 7)

    def test_write_backup_restore_round_trip(self):
        target = self.dir / "chat.md"
        created = writeguard.write_text(target, "first\n")
        self.assertTrue(created["created"])
        self.assertIsNone(created["backup"])
        replaced = writeguard.write_text(target, "second\n")
        self.assertFalse(replaced["created"])
        backup = Path(replaced["backup"])
        self.assertEqual(backup.parent, self.dir)
        self.assertEqual(backup.read_text(encoding="utf8"), "first\n")
        self.assertEqual(target.read_text(encoding="utf8"), "second\n")
        restored = writeguard.restore(target, backup)
        self.assertEqual(target.read_text(encoding="utf8"), "first\n")
        # Restore is reversible: its own backup holds "second".
        again = writeguard.restore(target, restored["backup"])
        self.assertEqual(target.read_text(encoding="utf8"), "second\n")
        self.assertTrue(again["backup"])
        self.assertFalse(list(self.dir.glob(".*.tmp-*")))

    def test_restore_rejects_foreign_backup(self):
        target = self.dir / "chat.md"
        other = self.dir / "other.md.bak-20270101-000000-abc123"
        writeguard.write_text(target, "x")
        other.write_text("y", encoding="utf8")
        with self.assertRaises(writeguard.WriteError):
            writeguard.restore(target, other)

    def test_path_guards(self):
        target = self.dir / "chat.md"
        target.write_text("x", encoding="utf8")
        for bad in (self.dir / ".." / "chat.md",
                    self.dir / "chat.md:stream",
                    "\\\\server\\share\\chat.md",
                    self.dir):
            with self.assertRaises(writeguard.WriteError, msg=str(bad)):
                writeguard.write_text(bad, "y")
        self.assertEqual(target.read_text(encoding="utf8"), "x")

    def test_symlink_and_hardlink_targets_refused(self):
        real = self.dir / "real.md"
        real.write_text("keep", encoding="utf8")
        link = self.dir / "link.md"
        try:
            link.symlink_to(real)
        except OSError:
            link = None
        if link is not None:
            with self.assertRaises(writeguard.WriteError):
                writeguard.write_text(link, "overwrite")
        hard = self.dir / "hard.md"
        try:
            os.link(real, hard)
        except OSError:
            hard = None
        if hard is not None:
            with self.assertRaises(writeguard.WriteError):
                writeguard.write_text(hard, "overwrite")
        self.assertEqual(real.read_text(encoding="utf8"), "keep")

    def test_failure_leaves_original_and_no_temp(self):
        target = self.dir / "chat.md"
        target.write_text("original", encoding="utf8")
        real_write = writeguard._write_new_file
        calls = []

        def flaky(path, data, mode):
            calls.append(path)
            if len(calls) > 1:
                raise OSError("disk full")
            return real_write(path, data, mode)

        with patch.object(writeguard, "_write_new_file", flaky):
            with self.assertRaises(OSError):
                writeguard.write_text(target, "replacement")
        self.assertEqual(target.read_text(encoding="utf8"), "original")
        self.assertFalse(list(self.dir.glob(".*.tmp-*")))

    def test_changed_after_preview_aborts(self):
        target = self.dir / "chat.md"
        target.write_text("previewed", encoding="utf8")
        _path, info = writeguard.validate_target(target)
        swapped = self.dir / "swapped.md"
        swapped.write_text("swapped in", encoding="utf8")
        os.replace(swapped, target)
        with self.assertRaises(writeguard.WriteError):
            writeguard._atomic_write(target, b"export", info)
        self.assertEqual(target.read_text(encoding="utf8"), "swapped in")

    def test_read_existing_cap_and_absence(self):
        self.assertEqual(writeguard.read_existing(self.dir / "no.md"),
                         (None, 0))
        target = self.dir / "big.md"
        target.write_bytes(b"x" * 100)
        self.assertEqual(writeguard.read_existing(target, cap=10),
                         (None, 100))
        data, size = writeguard.read_existing(target, cap=1000)
        self.assertEqual((len(data), size), (100, 100))


class NoTerminalToolTests(unittest.TestCase):
    def test_registry_has_no_terminal_or_file_write_tool(self):
        offered = toolreg.specs(web_enabled=True, desktop_enabled=True)
        names = {spec["function"]["name"] for spec in offered}
        self.assertIn("calculate", names)
        for forbidden in ("terminal", "shell", "run_command", "exec",
                          "write_file", "file_write", "desktop_terminal"):
            self.assertNotIn(forbidden, names)
            self.assertIsNone(toolreg.meta_for(forbidden, offered))

    def test_dispatch_rejects_terminal_before_approval(self):
        offered = toolreg.specs(web_enabled=True, desktop_enabled=True)
        approve = Mock(return_value=True)
        results = toolreg.dispatch(
            [("terminal", {"command": "rm -rf /"})], offered, 0,
            approve, threading.Event())
        self.assertTrue(
            results[0]["content"].startswith("Permission denied"))
        approve.assert_not_called()


@contextmanager
def mock_chat(window, **kwargs):
    plan = {"message": {"content":
            '{"steps":[{"title":"Calculate","tool":"calculate"}]}'}}
    with patch.object(core, "models",
                      return_value=[window.model.currentText().strip()]), \
            patch.object(core, "local_request") as request, \
            patch.object(core, "_stream", **kwargs) as stream:
        request.return_value.__enter__.return_value.json.return_value = plan
        yield stream


class BranchUiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "chat.json"
        patcher = patch.object(main, "STORE", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def wait(self, window):
        end = time.monotonic() + 30
        while window.worker and time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
        self.assertIsNone(window.worker)
        self.assertFalse(window.error, window.status.text())

    def test_edit_regenerate_switch_and_persistence(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.model.setCurrentText("demo")
        with mock_chat(w, return_value=[{"message": {"content": "a1"}}]):
            w.prompt.setDraft("u1")
            w.send()
            self.wait(w)
        self.assertTrue(w.editButton.isVisibleTo(w))
        self.assertTrue(w.regenButton.isVisibleTo(w))
        self.assertFalse(w.branchPrev.isVisibleTo(w))
        # Anchors/headings map document positions back to messages.
        found = {w.chat.message_at(pos)
                 for pos in range(w.chat.document().characterCount())}
        self.assertTrue({0, 1} <= found)
        with patch.object(main.QInputDialog, "getMultiLineText",
                          return_value=("u1 edited", True)), \
                mock_chat(w, return_value=[
                    {"message": {"content": "a1 edited"}}]):
            w.edit_message()
            self.wait(w)
        self.assertEqual(texts(w.messages),
                         [("user", "u1 edited"),
                          ("assistant", "a1 edited")])
        self.assertEqual(w.branchCount.text(), "2/2")
        w.switch_branch(-1)
        self.assertEqual(texts(w.messages), texts(chat(("u1", "a1"))))
        w.switch_branch(1)
        self.assertEqual(w.messages[0]["content"], "u1 edited")
        with mock_chat(w, return_value=[
                {"message": {"content": "a1 again"}}]):
            w.regenerate_message()
            self.wait(w)
        self.assertEqual(w.messages[-1]["content"], "a1 again")
        w.switch_branch(-1)  # latest point is the regenerate fork
        self.assertEqual(w.messages[-1]["content"], "a1 edited")
        reopened = main.Window()
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.states, w.states)
        self.assertEqual(texts(reopened.messages), texts(w.messages))

    def test_export_preview_backup_restore_and_privacy_rows(self):
        w = main.Window()
        self.addCleanup(w.close)
        w.lang.setCurrentText("English")
        w.messages.extend(chat(("u1", "a1")))
        w.render()
        target = self.dir / "export.md"
        target.write_text("old export\n", encoding="utf8")
        with patch.object(main.QFileDialog, "getSaveFileName",
                          return_value=(str(target), "Markdown (*.md)")), \
                patch.object(main, "approval_dialog",
                             return_value=False) as dialog:
            w.export_chat(0)
        self.assertIn("old export", dialog.call_args.args[1])
        self.assertEqual(target.read_text(encoding="utf8"), "old export\n")
        with patch.object(main.QFileDialog, "getSaveFileName",
                          return_value=(str(target), "Markdown (*.md)")), \
                patch.object(main, "approval_dialog", return_value=True):
            w.export_chat(0)
        self.assertIn("a1", target.read_text(encoding="utf8"))
        self.assertTrue(w._last_export[1])
        w.confirm = lambda _text: True
        w.restore_export()
        self.assertEqual(target.read_text(encoding="utf8"), "old export\n")
        panel = main.PrivacyPanel(w)
        rows = [panel.entries.item(i).text()
                for i in range(panel.entries.count())]
        self.assertIn("  Terminal command tool · not enabled", rows)
        self.assertIn("  File-write tool (model) · not enabled", rows)


if __name__ == "__main__":
    unittest.main()
