"""Knowledge upgrade: formats, multi-library, incremental index, citations.

Pure-logic tests; minimal docx/xlsx/pdf samples are constructed in-test
with the standard library, mirroring the parsers under test.
"""
import json
import os
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path
from unittest.mock import patch

import embeddings
import knowledge
import storage


def make_docx(path, paragraphs):
    body = "".join(
        f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs)
    xml = ('<?xml version="1.0"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/'
           'wordprocessingml/2006/main"><w:body>' + body
           + "</w:body></w:document>")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml)


def make_xlsx(path):
    workbook = (
        '<?xml version="1.0"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Data" sheetId="1" r:id="rId1"/>'
        '<sheet name="Notes" sheetId="2" r:id="rId2"/></sheets></workbook>')
    rels = (
        '<?xml version="1.0"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Target="worksheets/sheet2.xml"/></Relationships>')
    shared = (
        '<?xml version="1.0"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        "<si><t>alpha</t></si><si><t>beta</t></si></sst>")
    sheet1 = (
        '<?xml version="1.0"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData><row r="1"><c t="s"><v>0</v></c><c><v>42</v></c></row>'
        '<row r="3"><c t="s"><v>1</v></c>'
        '<c t="inlineStr"><is><t>gamma</t></is></c></row>'
        "</sheetData></worksheet>")
    sheet2 = (
        '<?xml version="1.0"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetData><row r="2"><c t="inlineStr"><is><t>delta note</t></is></c>'
        "</row></sheetData></worksheet>")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", rels)
        archive.writestr("xl/sharedStrings.xml", shared)
        archive.writestr("xl/worksheets/sheet1.xml", sheet1)
        archive.writestr("xl/worksheets/sheet2.xml", sheet2)


def make_pdf(path, content=b"BT (Hello PDF) Tj [(Sec) 20 (ond)] TJ ET"):
    stream = zlib.compress(content)
    path.write_bytes(
        b"%PDF-1.4\n1 0 obj<</Length " + str(len(stream)).encode()
        + b" /Filter/FlateDecode>>stream\n" + stream
        + b"\nendstream endobj\n%%EOF")


class FormatTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.folder = self.path / "docs"
        self.folder.mkdir()
        self.index = knowledge.KnowledgeIndex(self.path / "profile")

    def test_csv_rows_quoting_and_gb18030(self):
        raw = 'name,note\n"a,b",first\nsecond,目标词\n'.encode("gb18030")
        segments = knowledge.extract_document("x.csv", raw)
        self.assertEqual(segments[0], ("row 1", "name | note"))
        self.assertEqual(segments[1], ("row 2", "a,b | first"))
        self.assertIn("目标词", segments[2].text)

    def test_docx_paragraph_locations_and_search_citation(self):
        make_docx(self.folder / "report.docx",
                  ["Intro paragraph", "The needle is here", "Tail"])
        self.index.rebuild(self.folder)
        hits = self.index.search("needle")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].name, "report.docx")
        self.assertEqual(hits[0].location, "¶2")
        self.assertEqual(knowledge.format_citation(hits[0]),
                         "[report.docx · ¶2]")
        self.assertIn("needle", hits[0].snippet)

    def test_xlsx_sheets_shared_and_inline_strings(self):
        make_xlsx(self.folder / "book.xlsx")
        self.index.rebuild(self.folder)
        hit = self.index.search("gamma")[0]
        self.assertEqual(hit.location, "Data row 3")
        self.assertIn("beta", hit.snippet)
        hit = self.index.search("delta")[0]
        self.assertEqual(hit.location, "Notes row 2")
        hit = self.index.search("42")[0]
        self.assertEqual(hit.location, "Data row 1")

    def test_pdf_text_layer_subset_and_honest_failures(self):
        make_pdf(self.folder / "paper.pdf")
        self.index.rebuild(self.folder)
        hit = self.index.search("Hello")[0]
        self.assertEqual(hit.location, "p.1")
        self.assertIn("Second", hit.snippet)
        with self.assertRaises(knowledge.KnowledgeError) as ctx:
            knowledge.extract_document(
                "x.pdf", b"%PDF-1.4 /Encrypt stream\nBT ET\nendstream")
        self.assertEqual(ctx.exception.code, "encrypted_pdf")
        with self.assertRaises(knowledge.KnowledgeError) as ctx:
            knowledge.extract_document(
                "x.pdf", b"%PDF-1.4 stream\nBT ET\nendstream")
        self.assertEqual(ctx.exception.code, "pdf_no_text")
        with self.assertRaises(knowledge.KnowledgeError):
            knowledge.extract_document("x.pdf", b"not a pdf")

    def test_bad_and_hostile_documents_are_reported_not_fatal(self):
        (self.folder / "good.txt").write_text("findable text")
        (self.folder / "broken.docx").write_bytes(b"not a zip at all")
        with zipfile.ZipFile(self.folder / "evil.docx", "w") as archive:
            archive.writestr(
                "word/document.xml",
                '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e "boom">]>'
                "<w:document xmlns:w='urn:x'><w:body/></w:document>")
        stats = self.index.rebuild(self.folder)
        self.assertEqual(stats["errors"], 2)
        self.assertEqual(self.index.errors["broken.docx"], "parse_error")
        self.assertEqual(self.index.errors["evil.docx"], "parse_error")
        self.assertEqual(self.index.search("findable")[0].name, "good.txt")

    def test_zip_bomb_and_entry_caps_rejected(self):
        bomb = self.path / "bomb.docx"
        with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", b"0" * (2 * 1024 * 1024))
        with self.assertRaises(knowledge.KnowledgeError) as ctx:
            knowledge.extract_document("bomb.docx", bomb.read_bytes())
        self.assertEqual(ctx.exception.code, "zip_bomb")
        with patch.object(knowledge, "MAX_ROWS", 2):
            with self.assertRaises(knowledge.KnowledgeError) as ctx:
                knowledge.extract_document("x.csv", b"a\nb\nc\n")
            self.assertEqual(ctx.exception.code, "too_many_entries")
        with self.assertRaises(knowledge.KnowledgeError) as ctx:
            knowledge.extract_document("x.csv", b"a,b\n", deadline=0)
        self.assertEqual(ctx.exception.code, "parse_timeout")

    def test_oversized_document_skipped_with_error_code(self):
        (self.folder / "big.csv").write_text("a,b\n" + "x,y\n" * 20)
        (self.folder / "ok.txt").write_text("small")
        with patch.object(knowledge, "MAX_DOC_FILE", 10):
            self.index.rebuild(self.folder)
        self.assertEqual(self.index.errors, {"big.csv": "too_large"})
        self.assertEqual(self.index.search("small")[0].name, "ok.txt")

    def test_text_line_citation(self):
        (self.folder / "note.md").write_text("filler\n" * 50 + "needle here\n")
        self.index.rebuild(self.folder)
        hit = self.index.search("needle")[0]
        self.assertEqual(hit.location, "L51")
        self.assertEqual(hit[0], "note.md")
        self.assertIn("needle", hit[1])


class LibraryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.folder_a = self.path / "a"
        self.folder_b = self.path / "b"
        self.folder_a.mkdir()
        self.folder_b.mkdir()
        (self.folder_a / "note.md").write_text("apple orchard")
        (self.folder_b / "note.md").write_text("banana plantation")
        self.profile = self.path / "profile"
        self.index = knowledge.KnowledgeIndex(self.profile)

    def test_multi_library_isolation_scope_and_lifecycle(self):
        self.index.rebuild(self.folder_a)
        work = self.index.create_library("Work")
        self.assertEqual(self.index.active_id, work)
        self.index.rebuild(self.folder_b)
        # Current-library scope is isolated; all-scope sees both.
        self.assertEqual(self.index.search("apple"), [])
        self.assertEqual(self.index.search("banana")[0].library, "Work")
        hits = self.index.search("orchard plantation", scope="all")
        self.assertEqual({hit.library for hit in hits},
                         {"Default", "Work"})
        citation = knowledge.format_citation(
            next(h for h in hits if h.library == "Work"), True)
        self.assertTrue(citation.startswith("[Work / note.md"))
        with self.assertRaises(ValueError):
            self.index.create_library("work")  # duplicate, case-insensitive
        with self.assertRaises(ValueError):
            self.index.search("x", scope="everywhere")
        self.index.rename_library(work, "Projects")
        self.assertEqual(self.index.search("banana")[0].library, "Projects")
        # Persistence + switching back.
        reopened = knowledge.KnowledgeIndex(self.profile)
        self.assertEqual(len(reopened.libraries()), 2)
        default = next(lib["id"] for lib in reopened.libraries()
                       if lib["name"] == "Default")
        reopened.select_library(default)
        self.assertEqual(reopened.search("apple")[0].name, "note.md")
        self.assertEqual(reopened.search("banana"), [])
        reopened.delete_library(work)
        self.assertEqual(len(reopened.libraries()), 1)
        self.assertEqual(reopened.search("banana", scope="all"), [])
        with self.assertRaises(ValueError):
            reopened.delete_library(default)  # last library

    def test_legacy_single_library_migrates(self):
        note = self.folder_a / "note.md"
        info = note.stat()
        self.profile.mkdir(parents=True)
        (self.profile / "knowledge.json").write_text(json.dumps(dict(
            root=str(self.folder_a),
            files={"note.md": info.st_size},
            mtimes={"note.md": info.st_mtime_ns},
            limited=False)))
        index = knowledge.KnowledgeIndex(self.profile)
        self.assertFalse(index.file.error)
        self.assertEqual(index.libraries()[0]["name"], "Default")
        self.assertEqual(index.search("apple")[0].name, "note.md")
        stats = index.rebuild()
        self.assertEqual(stats["unchanged"], 1)
        data = storage.read_json(self.profile / "knowledge.json")
        self.assertEqual(data["version"], 2)
        # Mirror kept, canonicalised (Windows 8.3 short names resolve).
        self.assertEqual(Path(data["root"]), self.folder_a.resolve())
        self.assertEqual(data["files"], {"note.md": info.st_size})

    def test_incremental_stats_progress_and_deletion(self):
        (self.folder_a / "two.txt").write_text("second file")
        progress = []
        stats = self.index.rebuild(
            self.folder_a, progress=lambda d, t: progress.append((d, t)))
        self.assertEqual((stats["added"], stats["scanned"]), (2, 2))
        self.assertEqual(progress[-1], (2, 2))
        self.assertEqual(progress, sorted(progress))
        stats = self.index.rebuild()
        self.assertEqual((stats["unchanged"], stats["updated"]), (2, 0))
        # Touch only: mtime moves, extracted-text hash identical.
        note = self.folder_a / "note.md"
        stamp = note.stat().st_mtime_ns + 2_000_000_000
        os.utime(note, ns=(stamp, stamp))
        stats = self.index.rebuild()
        self.assertEqual((stats["unchanged"], stats["updated"]), (2, 0))
        # Same-size content edit with a newer mtime is an update.
        note.write_text("grape orchard")
        stamp += 2_000_000_000
        os.utime(note, ns=(stamp, stamp))
        stats = self.index.rebuild()
        self.assertEqual(stats["updated"], 1)
        self.assertEqual(self.index.search("grape")[0].name, "note.md")
        self.assertEqual(self.index.search("apple"), [])
        # Deletion drops the file from the index and from search.
        note.unlink()
        stats = self.index.rebuild()
        self.assertEqual(stats["removed"], 1)
        self.assertEqual(self.index.search("grape"), [])
        self.assertNotIn("note.md", self.index.file.data["files"])

    def test_hybrid_weights_documented_and_consistent(self):
        self.assertAlmostEqual(
            knowledge.HYBRID_VECTOR_WEIGHT + knowledge.HYBRID_KEYWORD_WEIGHT,
            1.0)
        self.assertEqual(knowledge.HYBRID_VECTOR_WEIGHT,
                         embeddings.HYBRID_VECTOR_WEIGHT)
        self.assertEqual(knowledge.HYBRID_KEYWORD_WEIGHT,
                         embeddings.HYBRID_KEYWORD_WEIGHT)


if __name__ == "__main__":
    unittest.main()
