"""Regression tests for the v1.0 final Codex security audit fixes.

Each test names the audit finding it locks in. Pure logic where
possible; Qt paths (routing/regen/compare lifecycle) are covered by
test_app-style wiring review, not duplicated here.
"""
import hashlib
import io
import os
import stat
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import agent_plan
import branches
import knowledge
import memory
import storage
import task_engine
import task_history
import tools
import updater
import writeguard


class KnowledgeAuditTests(unittest.TestCase):
    def test_04_hit_tuple_subclass_importable(self):
        hit = knowledge.Hit("a.md", "snippet", "L1", "Default")
        self.assertEqual(hit, ("a.md", "snippet"))
        self.assertEqual((hit.location, hit.library), ("L1", "Default"))

    def test_08_zip_rejects_bzip2_part(self):
        buffer = io.BytesIO()
        try:
            with zipfile.ZipFile(buffer, "w",
                                 zipfile.ZIP_BZIP2) as archive:
                archive.writestr("word/document.xml", "<x/>")
        except (RuntimeError, NotImplementedError):
            self.skipTest("bz2 unavailable")
        with self.assertRaises(knowledge.KnowledgeError):
            knowledge.extract_document("x.docx", buffer.getvalue())

    def test_09_utf16_doctype_rejected(self):
        xml = ('<?xml version="1.0" encoding="UTF-16"?>'
               '<!DOCTYPE x [<!ENTITY e "boom">]>'
               '<w:document xmlns:w="urn:x"><w:body>'
               '<w:p><w:r><w:t>&e;</w:t></w:r></w:p>'
               '</w:body></w:document>')
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml", xml.encode("utf-16"))
        with self.assertRaises(knowledge.KnowledgeError):
            knowledge.extract_document("x.docx", buffer.getvalue())

    def test_10_long_sheet_name_capped_in_citation(self):
        # A huge sheet name must not be copied into every row segment.
        workbook = ('<?xml version="1.0"?><workbook '
                    'xmlns="urn:x" xmlns:r="urn:y"><sheets>'
                    f'<sheet name="{"S" * 5000}" sheetId="1" r:id="rId1"/>'
                    '</sheets></workbook>')
        rels = ('<?xml version="1.0"?><Relationships xmlns="urn:z">'
                '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
                '</Relationships>')
        sheet = ('<?xml version="1.0"?><worksheet xmlns="urn:x">'
                 '<sheetData><row r="1"><c t="inlineStr"><is>'
                 '<t>hello</t></is></c></row></sheetData></worksheet>')
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("xl/workbook.xml", workbook)
            archive.writestr("xl/_rels/workbook.xml.rels", rels)
            archive.writestr("xl/worksheets/sheet1.xml", sheet)
        segments = knowledge.extract_document("x.xlsx", buffer.getvalue())
        self.assertLessEqual(len(segments[0].location), 80)

    def test_11_pdf_unclosed_array_terminates(self):
        content = b"BT [(" + b"a\\" * 4000
        raw = (b"%PDF-1.4\n1 0 obj\nstream\n" + content
               + b"\nendstream\nendobj\n")
        with self.assertRaises(knowledge.KnowledgeError):
            knowledge.extract_document("x.pdf", raw)

    def test_11_pdf_show_operators_still_extract(self):
        content = b"BT (Hello) Tj [(wor) 10 (ld)] TJ <486578> Tj ET"
        raw = (b"%PDF-1.4\n1 0 obj\nstream\n" + content
               + b"\nendstream\nendobj\n")
        segments = knowledge.extract_document("x.pdf", raw)
        self.assertIn("Hello", segments[0].text)
        self.assertIn("world", segments[0].text.replace(" ", ""))
        self.assertIn("Hex", segments[0].text)

    def test_20_same_folder_two_libraries_citations_align(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            folder = path / "docs"
            folder.mkdir()
            (folder / "a.md").write_text("apple orchard fruit")
            (folder / "b.md").write_text("zebra unique token")

            class FakeFile:
                data = []

                def commit(self, data):
                    self.data = data

            class FakeVectors:
                mode = "TF-IDF"
                file = FakeFile()

                def prune(self, *args):
                    pass

                def rank(self, kind, query, texts, scores,
                         cancelled=lambda: False):
                    return scores

            index = knowledge.KnowledgeIndex(
                path / "profile", vectors=FakeVectors(), semantic=True)
            index.rebuild(folder)
            index.create_library("Work")
            index.rebuild(folder)
            hits = index.search("zebra token", scope="all")
            self.assertTrue(hits)
            for hit in hits:
                if "zebra" in hit[1]:
                    self.assertEqual(hit.name, "b.md")


class BranchMemoryAuditTests(unittest.TestCase):
    def test_02_fork_past_depth_cap_rolls_back(self):
        user = {"role": "user", "content": "q"}
        assistant = {"role": "assistant", "content": "a"}

        def nest(depth):
            if depth == 0:
                return []
            return [{"at": 0, "active": 0, "variants": [
                {"messages": [dict(user), dict(assistant)],
                 "branches": nest(depth - 1)},
                {"messages": [dict(user)], "branches": []}]}]

        chat = [dict(user), dict(assistant)]
        state = {"branches": nest(branches.MAX_DEPTH + 1)}
        before = repr(state)
        with self.assertRaises(branches.BranchError):
            branches.edit_user(chat, state, 1, "edited")
        self.assertEqual(repr(state), before)
        self.assertEqual(chat[1]["content"], "a")

    def test_03_all_pinned_remember_fails_loudly(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(memory, "LIMIT", 3):
            store = memory.MemoryStore(Path(tmp))
            for text in ("fact one", "fact two", "fact three"):
                store.remember(text, "s")
            for entry in list(store.entries):
                store.set_pinned(entry["id"], True)
            with self.assertRaises(ValueError):
                store.remember("fact four", "s")
            self.assertEqual(len(store.entries), 3)
            self.assertNotIn("fact four",
                             [e["text"] for e in store.entries])

    def test_19_delete_fact_drops_quoting_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = memory.MemoryStore(Path(tmp))
            store.remember("I live in Oslo city", "s")
            entries = store.entries.copy()
            store._put(entries,
                       "chat\n• I live in Oslo city and more",
                       "summary", "s", ["auto"])
            store._save(entries)
            fact = next(e for e in store.entries
                        if e["kind"] != "summary")
            store.delete(fact["id"])
            self.assertEqual(store.entries, [])
            self.assertEqual(store.context("Oslo"), "")

    def test_19_expiry_propagates_to_quoting_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = memory.MemoryStore(Path(tmp))
            store.remember("I live in Oslo city", "s")
            entries = store.entries.copy()
            store._put(entries,
                       "chat\n• I live in Oslo city and more",
                       "summary", "s", ["auto"])
            store._save(entries)
            fact = next(e for e in store.entries
                        if e["kind"] != "summary")
            store.set_expiry(fact["id"], 7)
            summary = next(e for e in store.entries
                           if e["kind"] == "summary")
            self.assertIn("expires", summary)


class WriteGuardAuditTests(unittest.TestCase):
    def test_05_snapshot_binds_preview_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "chat.md"
            target.write_text("original content")
            expected = writeguard.snapshot(target)
            # Same-size in-place change after preview.
            target.write_text("ORIGINAL CONTENT")
            with self.assertRaises(writeguard.WriteError):
                writeguard.write_text(target, "export",
                                      expected=expected)
            self.assertEqual(target.read_text(), "ORIGINAL CONTENT")

    def test_05_snapshot_detects_new_file_appearing(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "chat.md"
            expected = writeguard.snapshot(target)
            target.write_text("surprise")
            with self.assertRaises(writeguard.WriteError):
                writeguard.write_text(target, "export",
                                      expected=expected)

    @unittest.skipIf(os.name != "posix", "POSIX modes only")
    def test_06_permissions_not_widened(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "chat.md"
            writeguard.write_text(target, "new export")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            os.chmod(target, 0o640)
            writeguard.write_text(target, "replaced")
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)


class StorageAuditTests(unittest.TestCase):
    def test_16_task_history_null_record_invalid(self):
        self.assertFalse(task_history.valid_history([None]))
        self.assertFalse(task_history.valid_history([{"state": "x"}]))

    def test_16_dpapi_envelope_null_is_value_error(self):
        with self.assertRaises(ValueError):
            storage._maybe_unwrap({storage._ENVELOPE: None})
        with self.assertRaises(ValueError):
            storage._maybe_unwrap({storage._ENVELOPE: ["x"]})

    def test_15_plaintext_over_cap_rejected_on_read(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(storage, "MAX_JSON", 16):
            path = Path(tmp) / "chat.json"
            path.write_text('["' + "x" * 100 + '"]')
            with self.assertRaises(storage.JsonTooLarge):
                storage.read_json(path)


class ToolAuditTests(unittest.TestCase):
    def test_13_result_status_classification(self):
        self.assertEqual(tools.result_status("42"), "ok")
        self.assertEqual(tools.result_status("Invalid expression"),
                         "failed")
        self.assertEqual(tools.result_status("Tool error: boom"),
                         "failed")
        self.assertEqual(
            tools.result_status("Dry run only. No desktop change."),
            "failed")
        self.assertEqual(tools.result_status("Permission denied: x"),
                         "denied")

    def test_13_dispatch_status_and_events(self):
        events = []
        result, = tools.dispatch(
            [("calculate", {"expression": "1/0"})], tools.specs(), 0,
            lambda *a: True, threading.Event(),
            on_event=lambda n, p: events.append((n, p)))
        self.assertEqual(result["_status"], "failed")
        self.assertEqual(events,
                         [("calculate", "begin"), ("calculate", "fail")])

    def test_12_approval_past_deadline_never_executes(self):
        clock = [1000.0]
        engine = task_engine.TaskEngine(deadline_seconds=10,
                                        clock=lambda: clock[0])
        engine.transition("RUNNING")

        def approve(*_args):
            clock[0] += 60  # user approves a minute too late
            return True

        result, = tools.dispatch(
            [("calculate", {"expression": "1+1"})], tools.specs(), 0,
            approve, threading.Event(), engine=engine)
        self.assertTrue(result["content"].startswith(
            "Permission denied"))
        self.assertEqual(result["_status"], "denied")

    def test_12_retry_consumes_budget(self):
        engine = task_engine.TaskEngine(max_calls=1)
        engine.transition("RUNNING")
        calls = []

        def boom(*_args, **_kwargs):
            calls.append(1)
            raise RuntimeError("down")

        with patch.object(tools.web, "search", boom):
            result, = tools.dispatch(
                [("web_search", {"query": "hello"})],
                tools.specs(web_enabled=True), 0,
                lambda *a: True, threading.Event(), engine=engine)
        self.assertEqual(result["content"], "Tool failed")
        self.assertEqual(len(calls), 1)  # no budget left for a retry

    def test_13_plan_abandon_returns_active_to_pending(self):
        tracker = agent_plan.PlanTracker(
            [{"title": "step", "tool": "calculate"}])
        tracker.begin("calculate")
        tracker.abandon()
        self.assertEqual(tracker.done, 0)
        self.assertIsNone(tracker.active)


class UpdaterAuditTests(unittest.TestCase):
    def test_07_install_rejects_swapped_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            downloaded = Path(tmp) / "LocalAgent-1.0.0.exe"
            downloaded.write_bytes(b"swapped")
            with self.assertRaises(updater.UpdateError):
                updater.install_and_restart(
                    downloaded, target=Path(tmp) / "LocalAgent.exe",
                    pid=4242, spawn=lambda *a, **k: None,
                    sha256=hashlib.sha256(b"genuine").hexdigest())

    def test_07_install_requires_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            downloaded = Path(tmp) / "LocalAgent-1.0.0.exe"
            downloaded.write_bytes(b"new")
            with self.assertRaises(updater.UpdateError):
                updater.install_and_restart(
                    downloaded, target=Path(tmp) / "LocalAgent.exe",
                    pid=4242, spawn=lambda *a, **k: None)


if __name__ == "__main__":
    unittest.main()
