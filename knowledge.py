"""User-initiated, bounded local folder indexes and keyword/hybrid search.

Multiple named libraries share one profile file. The stored document keeps
a top-level mirror of the active library (root/files/mtimes/limited) so
older builds can still read the active library, and a legacy single-library
document is migrated in memory on load and persisted on the next commit.

Formats are parsed locally with the standard library only: plain text,
Markdown, Python and JSON verbatim; CSV via the csv module; Word (.docx)
and Excel (.xlsx) via zipfile + XML; PDF via a bounded text-layer subset
(uncompressed/FlateDecode content streams, Tj/TJ text operators). There is
no OCR and no support for encrypted or scanned PDFs -- those are reported
as explicit per-file errors, never silently treated as indexed. Extracted
document text is untrusted data; callers frame it before it reaches a
model (see tools.data_block / attachment handling).
"""
import copy
import csv
import hashlib
import io
import os
import re
import stat
import time
import uuid
import zipfile
import zlib
from pathlib import Path
from xml.etree import ElementTree

from embeddings import VectorIndex, LIMITS, digest, lexical
from memory import tokens
from storage import JsonFile, PROFILE, REPARSE_POINT, valid_text

TEXT_EXTENSIONS = {".txt", ".md", ".py", ".json"}
DOC_EXTENSIONS = {".csv", ".docx", ".xlsx", ".pdf"}
EXTENSIONS = TEXT_EXTENSIONS | DOC_EXTENSIONS
MAX_FILE = 256 * 1024            # plain-text formats
MAX_DOC_FILE = 4 * 1024 * 1024   # csv/docx/xlsx/pdf (compressed containers)
MAX_BYTES = 16 * 1024 * 1024     # total indexed source bytes per library
MAX_FILES = 1000
MAX_VISITS = 20000
MAX_LIBRARIES = 32
MAX_SEGMENTS = 5000              # paragraphs / rows / pages per document
MAX_TEXT_CHARS = 512 * 1024      # extracted characters per document
MAX_ROWS = 5000
MAX_COLS = 64
MAX_CELL_CHARS = 1000
MAX_SHEETS = 32
MAX_ZIP_MEMBERS = 512
MAX_ZIP_UNCOMPRESSED = 16 * 1024 * 1024
MAX_ZIP_PART = 8 * 1024 * 1024
MAX_PDF_STREAMS = 200
MAX_PDF_STREAM_BYTES = 2 * 1024 * 1024
PARSE_DEADLINE_SECONDS = 5.0     # per document, checked between entries
# Hybrid ranking weights, applied in embeddings.VectorIndex.rank:
# 70% vector cosine (floored) + 30% normalised TF-IDF keyword score.
HYBRID_VECTOR_WEIGHT = 0.7
HYBRID_KEYWORD_WEIGHT = 0.3
ERROR_CODES = {
    "binary", "parse_error", "parse_timeout", "too_large", "unreadable",
    "pdf_no_text", "encrypted_pdf", "zip_bomb", "too_many_entries",
}
BINARY = re.compile(rb"[\x00-\x08\x0b\x0e-\x1f]")
_LIBRARY_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")
DEFAULT_LIBRARY_NAME = "Default"


class KnowledgeError(ValueError):
    """A document could not be parsed; ``code`` is safe to store/show."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code if code in ERROR_CODES else "parse_error"


class Segment(tuple):
    """One located piece of a document: (location label, text).

    Location is "" for plain text (line numbers are computed at hit
    time), otherwise a stable label such as "¶3", "row 4",
    "Sheet1 row 4" or "p.2".
    """

    __slots__ = ()

    def __new__(cls, location, text):
        return super().__new__(cls, (location, text))

    @property
    def location(self):
        return self[0]

    @property
    def text(self):
        return self[1]


class Hit(tuple):
    """A search result: (name, snippet) plus citation metadata.

    Tuple equality with plain (name, snippet) pairs is preserved for
    existing callers; ``location``/``library`` carry the citation.
    """

    # No __slots__: CPython forbids non-empty slots on tuple subclasses
    # (variable-length builtins), and declaring them made the whole
    # app fail to import.
    def __new__(cls, name, snippet, location="", library=""):
        hit = super().__new__(cls, (name, snippet))
        hit.location = location
        hit.library = library
        return hit

    @property
    def name(self):
        return self[0]

    @property
    def snippet(self):
        return self[1]


def format_citation(hit, include_library=False):
    """One-line verifiable citation, e.g. [notes/a.docx · ¶3]."""
    label = hit.name
    if include_library and hit.library:
        label = hit.library + " / " + label
    if hit.location:
        label += " · " + hit.location
    return "[" + label + "]"


def file_limit(name):
    return MAX_DOC_FILE if Path(name).suffix.lower() in DOC_EXTENSIONS else MAX_FILE


def safe_relative(name):
    if not valid_text(name, 4096) or "\0" in name or (os.name != "nt" and "\\" in name):
        return False
    p = Path(name)
    return (not p.anchor and str(p) == name and p.suffix.lower() in EXTENSIONS
            and all(not part.startswith(".") and ":" not in part for part in p.parts))


def _valid_root(root, allow_empty=False):
    if root == "":
        return allow_empty
    return (valid_text(root, 4096) and "\0" not in root
            and Path(root).is_absolute()
            and not Path(root).drive.startswith("\\\\")
            and ".." not in Path(root).parts)


def _valid_files(files, mtimes, hashes, errors):
    if not isinstance(files, dict) or len(files) > MAX_FILES:
        return False
    if not isinstance(mtimes, dict) or mtimes.keys() != files.keys():
        return False
    if any(type(t) is not int for t in mtimes.values()):
        return False
    if not isinstance(hashes, dict) or not hashes.keys() <= files.keys():
        return False
    if any(not isinstance(h, str) or not _HASH.match(h) for h in hashes.values()):
        return False
    if not isinstance(errors, dict) or len(errors) > MAX_FILES:
        return False
    if any(not safe_relative(name) or code not in ERROR_CODES
           for name, code in errors.items()):
        return False
    total = 0
    for name, size in files.items():
        if not safe_relative(name) or type(size) is not int \
                or not 0 <= size <= file_limit(name):
            return False
        total += size
    return total <= MAX_BYTES


def _valid_library(lib):
    if not isinstance(lib, dict) or set(lib) != {
            "id", "name", "root", "files", "mtimes", "hashes", "limited", "errors"}:
        return False
    if not isinstance(lib["id"], str) or not _LIBRARY_ID.match(lib["id"]):
        return False
    if not valid_text(lib["name"], 60) \
            or any(ord(c) < 32 for c in lib["name"]):
        return False
    if not _valid_root(lib["root"], allow_empty=True) \
            or type(lib["limited"]) is not bool:
        return False
    if lib["root"] == "" and lib["files"]:
        return False
    return _valid_files(lib["files"], lib["mtimes"], lib["hashes"], lib["errors"])


def valid_index(data):
    if not isinstance(data, dict):
        return False
    if "libraries" in data:
        libraries = data["libraries"]
        if data.get("version") != 2 or not isinstance(libraries, list) \
                or not 1 <= len(libraries) <= MAX_LIBRARIES:
            return False
        if not all(_valid_library(lib) for lib in libraries):
            return False
        ids = [lib["id"] for lib in libraries]
        if len(set(ids)) != len(ids) or data.get("active") not in ids:
            return False
        # The top-level mirror is derived data for older builds.
        # A stale or corrupt mirror (older build rewrote the top
        # level, partial edit) must not lock the whole knowledge
        # base when the canonical libraries are intact: _normalize
        # rebuilds the mirror from the active library and the
        # repaired document is persisted on the next commit.
        return True
    # Legacy single-library document. An empty root with no files is
    # the pre-v2 "nothing indexed yet" state, not corruption: locking
    # the whole knowledge base over it left no repair path.
    files = data.get("files")
    if not _valid_root(data.get("root"), allow_empty=files == {}) \
            or type(data.get("limited")) is not bool:
        return False
    if not isinstance(files, dict):
        return False
    mtimes = data.get("mtimes", {name: 0 for name in files})
    return _valid_files(files, mtimes, {}, {})


def _empty_library(lib_id="default", name=DEFAULT_LIBRARY_NAME):
    return dict(id=lib_id, name=name, root="", files={}, mtimes={},
                hashes={}, limited=False, errors={})


def _normalize(data):
    """Return a v2 document for a valid stored value ({} / legacy / v2)."""
    if not data:
        libraries, active = [_empty_library()], "default"
    elif "libraries" in data:
        # Rebuild through _document so a stale/corrupt mirror (or
        # smuggled extra keys) is dropped, never trusted.
        return _document(copy.deepcopy(data["libraries"]), data["active"])
    else:
        lib = _empty_library()
        lib.update(root=data["root"], files=dict(data["files"]),
                   mtimes=dict(data.get("mtimes")
                               or {name: 0 for name in data["files"]}),
                   limited=data["limited"])
        libraries, active = [lib], "default"
    return _document(libraries, active)


def _document(libraries, active):
    current = next(lib for lib in libraries if lib["id"] == active)
    return dict(version=2, active=active, libraries=libraries,
                root=current["root"], files=current["files"],
                mtimes=current["mtimes"], limited=current["limited"])


def visible(path):
    info = path.lstat()
    blocked = getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 0x2) | REPARSE_POINT
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & blocked:
        return None
    return info


def _read_bytes(root, name, size):
    # Recheck every component on search, including after an index reload.
    if not safe_relative(name):
        return None
    try:
        if visible(root) is None:
            return None  # root itself is a link/reparse point
        resolved_root = root.resolve(strict=True)
    except OSError:
        return None
    path = root
    for part in Path(name).parts:
        path = path / part
        info = visible(path)
        if info is None:
            return None
    if not stat.S_ISREG(info.st_mode) or info.st_size != size \
            or size > file_limit(name):
        return None
    if not path.resolve(strict=True).is_relative_to(resolved_root):
        return None
    if os.name == "posix":
        # Traverse by descriptor to prevent component swaps between lstat and open.
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
        parent = os.open(root, flags)
        try:
            for part in Path(name).parts[:-1]:
                child = os.open(part, flags, dir_fd=parent)
                os.close(parent)
                parent = child
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        finally:
            os.close(parent)
        stream = os.fdopen(fd, "rb")
    else:
        stream = path.open("rb")
    with stream:
        opened = os.fstat(stream.fileno())
        if (not stat.S_ISREG(opened.st_mode) or not os.path.samestat(info, opened)
                or opened.st_nlink != 1 or not path.resolve(strict=True).is_relative_to(resolved_root)):
            return None
        raw = stream.read(size + 1)
    return raw if len(raw) == size else None


def read_text(root, name, size):
    raw = _read_bytes(root, name, size)
    if raw is None or BINARY.search(raw):
        return None
    return raw.decode("utf-8-sig")


# -- Document extraction (standard library only, bounded, untrusted) ----

def _check_deadline(deadline):
    if deadline is not None and time.monotonic() > deadline:
        raise KnowledgeError("parse_timeout")


class _Budget:
    """Incremental segment budget: charge each segment (location +
    text) as it is produced, so a hostile document hits the cap
    before the extracted output is fully materialised in memory."""

    def __init__(self):
        self.segments = []
        self.total = 0

    def add(self, location, text):
        if len(self.segments) >= MAX_SEGMENTS:
            raise KnowledgeError("too_many_entries")
        self.total += len(location) + len(text)
        if self.total > MAX_TEXT_CHARS:
            raise KnowledgeError("too_large")
        self.segments.append(Segment(location, text))


def _bounded_segments(segments):
    budget = _Budget()
    for location, text in segments:
        budget.add(location, text)
    return budget.segments


def _decode_text(raw):
    if BINARY.search(raw):
        raise KnowledgeError("binary")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise KnowledgeError("parse_error") from None


def _extract_csv(raw, deadline):
    if BINARY.search(raw):
        raise KnowledgeError("binary")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            # Chinese/Japanese Excel exports are often GB18030/Shift-JIS
            # family; GB18030 is the wider net and still strict.
            text = raw.decode("gb18030")
        except UnicodeDecodeError:
            raise KnowledgeError("parse_error") from None
    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    budget = _Budget()
    try:
        reader = csv.reader(io.StringIO(text, newline=""), dialect)
        for number, row in enumerate(reader, 1):
            _check_deadline(deadline)
            if number > MAX_ROWS:
                raise KnowledgeError("too_many_entries")
            cells = [cell.strip()[:MAX_CELL_CHARS] for cell in row[:MAX_COLS]]
            if any(cells):
                budget.add(f"row {number}", " | ".join(cells))
    except csv.Error:
        raise KnowledgeError("parse_error") from None
    return budget.segments


def _zip_parts(raw):
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        raise KnowledgeError("parse_error") from None
    infos = archive.infolist()
    if len(infos) > MAX_ZIP_MEMBERS:
        raise KnowledgeError("too_many_entries")
    if sum(info.file_size for info in infos) > MAX_ZIP_UNCOMPRESSED:
        raise KnowledgeError("zip_bomb")
    return archive


def _zip_read(archive, name):
    try:
        info = archive.getinfo(name)
    except KeyError:
        return None
    # OOXML parts are stored or deflated. Other algorithms (bzip2,
    # lzma) decompress inside zipfile without an output cap, so a
    # lying size header could force unbounded allocation before our
    # read limit applies; refuse them before any decompression.
    if info.compress_type not in (zipfile.ZIP_STORED,
                                  zipfile.ZIP_DEFLATED):
        raise KnowledgeError("parse_error")
    if info.file_size > MAX_ZIP_PART:
        raise KnowledgeError("too_large")
    if info.file_size > 1024 * 1024 \
            and info.file_size > 100 * max(1, info.compress_size):
        raise KnowledgeError("zip_bomb")
    try:
        with archive.open(info) as stream:
            data = stream.read(MAX_ZIP_PART + 1)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error):
        raise KnowledgeError("parse_error") from None
    if len(data) > MAX_ZIP_PART:
        raise KnowledgeError("too_large")
    return data


def _xml(data):
    if data is None:
        raise KnowledgeError("parse_error")
    # ElementTree does not fetch external entities, but reject DTDs
    # outright so entity-expansion payloads never reach the parser.
    # A byte scan alone is bypassed by UTF-16/32 (NUL between chars),
    # so decode wide encodings first and scan the text as well.
    lowered = data.lower()
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        raise KnowledgeError("parse_error")
    wide = None
    if data.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        wide = "utf-32"
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        wide = "utf-16"
    elif data[:4] in (b"<\x00?\x00", b"\x00<\x00?"):
        wide = "utf-16-le" if data[:1] == b"<" else "utf-16-be"
    elif data[:4] in (b"<\x00\x00\x00", b"\x00\x00\x00<"):
        wide = "utf-32-le" if data[:1] == b"<" else "utf-32-be"
    if wide is not None:
        try:
            text = data.decode(wide).lower()
        except (UnicodeDecodeError, ValueError):
            raise KnowledgeError("parse_error") from None
        if "<!doctype" in text or "<!entity" in text:
            raise KnowledgeError("parse_error")
    try:
        return ElementTree.fromstring(data)
    except (ElementTree.ParseError, ValueError, LookupError,
            UnicodeDecodeError):
        raise KnowledgeError("parse_error") from None


def _local(tag):
    return tag.rpartition("}")[2]


def _extract_docx(raw, deadline):
    archive = _zip_parts(raw)
    root = _xml(_zip_read(archive, "word/document.xml"))
    budget = _Budget()
    number = 0
    nodes = 0
    for para in root.iter():
        nodes += 1
        if nodes > 400000:
            raise KnowledgeError("too_many_entries")
        if _local(para.tag) != "p":
            continue
        number += 1
        _check_deadline(deadline)
        if number > MAX_SEGMENTS:
            raise KnowledgeError("too_many_entries")
        parts = []
        size = 0
        for node in para.iter():
            nodes += 1
            if nodes > 400000:
                raise KnowledgeError("too_many_entries")
            kind = _local(node.tag)
            piece = None
            if kind == "t" and node.text:
                piece = node.text
            elif kind == "tab":
                piece = " "
            elif kind in ("br", "cr"):
                piece = "\n"
            if piece is not None:
                size += len(piece)
                if budget.total + size > MAX_TEXT_CHARS:
                    raise KnowledgeError("too_large")
                parts.append(piece)
        text = "".join(parts).strip()
        if text:
            budget.add(f"¶{number}", text)
    return budget.segments


def _xlsx_sheets(archive):
    workbook = _xml(_zip_read(archive, "xl/workbook.xml"))
    targets = {}
    rels = _zip_read(archive, "xl/_rels/workbook.xml.rels")
    if rels is not None:
        for rel in _xml(rels).iter():
            if _local(rel.tag) == "Relationship":
                targets[rel.get("Id")] = rel.get("Target") or ""
    sheets = []
    for node in workbook.iter():
        if _local(node.tag) != "sheet":
            continue
        rid = next((v for k, v in node.attrib.items()
                    if _local(k) == "id"), None)
        target = targets.get(rid, "")
        if target.startswith("/"):
            part = target.lstrip("/")
        elif target:
            part = "xl/" + target.lstrip("./")
        else:
            part = f"xl/worksheets/sheet{len(sheets) + 1}.xml"
        # Cap the sheet name: it is repeated in every row's citation,
        # so an unbounded name is a memory amplifier.
        sheets.append(((node.get("name") or f"Sheet{len(sheets) + 1}")[:64],
                       part))
        if len(sheets) > MAX_SHEETS:
            raise KnowledgeError("too_many_entries")
    if not sheets:
        raise KnowledgeError("parse_error")
    return sheets


def _extract_xlsx(raw, deadline):
    archive = _zip_parts(raw)
    shared = []
    shared_chars = 0
    data = _zip_read(archive, "xl/sharedStrings.xml")
    if data is not None:
        for item in _xml(data).iter():
            if _local(item.tag) == "si":
                # Cells keep at most MAX_CELL_CHARS, so longer shared
                # strings are truncated and the table total is capped
                # as it is built, not after.
                value = "".join(
                    node.text or "" for node in item.iter()
                    if _local(node.tag) == "t")[:MAX_CELL_CHARS * 2]
                shared_chars += len(value)
                if shared_chars > MAX_TEXT_CHARS:
                    raise KnowledgeError("too_large")
                shared.append(value)
                if len(shared) > MAX_SEGMENTS * 4:
                    raise KnowledgeError("too_many_entries")
    budget = _Budget()
    for sheet_name, part in _xlsx_sheets(archive):
        data = _zip_read(archive, part)
        if data is None:
            continue
        rows = 0
        for row in _xml(data).iter():
            if _local(row.tag) != "row":
                continue
            rows += 1
            _check_deadline(deadline)
            if rows > MAX_ROWS:
                raise KnowledgeError("too_many_entries")
            cells = []
            for cell in row:
                if _local(cell.tag) != "c" or len(cells) >= MAX_COLS:
                    continue
                kind = cell.get("t")
                value = ""
                for node in cell.iter():
                    tag = _local(node.tag)
                    if tag == "v" and node.text is not None:
                        value = node.text[:MAX_CELL_CHARS * 2]
                    elif tag == "t" and node.text \
                            and len(value) <= MAX_CELL_CHARS * 2:
                        value = (value + node.text)[:MAX_CELL_CHARS * 2]
                if kind == "s":
                    try:
                        value = shared[int(value)]
                    except (ValueError, IndexError):
                        value = ""
                cells.append(value.strip()[:MAX_CELL_CHARS])
            if any(cells):
                number = row.get("r") or str(rows)
                if not number.isdigit() or len(number) > 12:
                    number = str(rows)
                budget.add(f"{sheet_name} row {number}",
                           " | ".join(cells))
    return budget.segments


# PDF text extraction uses a single-pass scanner, not regexes: the
# previous show-operator pattern backtracked catastrophically on
# unclosed string arrays, and a regex run cannot be interrupted by
# the parse deadline.
_PDF_SHOW_OPS = {b"Tj", b"TJ", b"'", b'"'}


def _pdf_unescape(raw):
    out = bytearray()
    i = 0
    escapes = {ord("n"): 10, ord("r"): 13, ord("t"): 9,
               ord("("): 40, ord(")"): 41, ord("\\"): 92}
    while i < len(raw):
        byte = raw[i]
        if byte == 0x5C and i + 1 < len(raw):  # backslash
            nxt = raw[i + 1]
            if nxt in escapes:
                out.append(escapes[nxt])
                i += 2
            elif 48 <= nxt <= 55:  # up to three octal digits
                j = i + 1
                while j < min(i + 4, len(raw)) and 48 <= raw[j] <= 55:
                    j += 1
                out.append(int(raw[i + 1:j], 8) & 0xFF)
                i = j
            else:
                out.append(nxt)
                i += 2
        else:
            out.append(byte)
            i += 1
    return bytes(out)


def _pdf_decode(raw):
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")


def _pdf_streams(raw):
    """Content-stream bodies via linear search (no regex)."""
    streams = []
    pos = 0
    while True:
        start = raw.find(b"stream", pos)
        if start < 0:
            return streams
        if raw[max(0, start - 3):start] == b"end":
            pos = start + 6
            continue
        body = start + 6
        if raw[body:body + 2] == b"\r\n":
            body += 2
        elif raw[body:body + 1] in (b"\r", b"\n"):
            body += 1
        else:
            pos = start + 6
            continue
        end = raw.find(b"endstream", body)
        if end < 0:
            return streams
        streams.append(raw[body:end].rstrip(b"\r\n"))
        if len(streams) > MAX_PDF_STREAMS:
            raise KnowledgeError("too_many_entries")
        pos = end + 9


def _pdf_literal(content, start):
    """(inner_bytes, next_index) for a (...) string at start."""
    depth = 1
    index = start + 1
    size = len(content)
    while index < size and depth:
        byte = content[index]
        if byte == 0x5C:  # backslash escape
            index += 2
            continue
        if byte == 0x28:
            depth += 1
        elif byte == 0x29:
            depth -= 1
        index += 1
    if depth:
        return content[start + 1:], size
    return content[start + 1:index - 1], index


def _pdf_hex(content, start):
    """(decoded_text_or_None, next_index) for a <...> string."""
    end = content.find(b">", start + 1)
    if end < 0:
        return None, len(content)
    digits = re.sub(rb"\s", b"", content[start + 1:end])
    if len(digits) % 2:
        digits += b"0"
    try:
        return _pdf_decode(bytes.fromhex(digits.decode())), end + 1
    except ValueError:
        return None, end + 1


def _pdf_pieces(content, deadline):
    """Text shown by Tj/TJ/'/\" operators, one linear pass."""
    pieces = []
    pending = []
    index = 0
    size = len(content)
    steps = 0
    while index < size:
        steps += 1
        if steps % 8192 == 0:
            _check_deadline(deadline)
        byte = content[index]
        if byte == 0x28:  # (literal)
            inner, index = _pdf_literal(content, index)
            pending = [_pdf_decode(_pdf_unescape(inner))]
        elif byte == 0x5B:  # [array of strings/numbers]
            pending = []
            index += 1
            while index < size and content[index] != 0x5D:
                steps += 1
                if steps % 8192 == 0:
                    _check_deadline(deadline)
                inner_byte = content[index]
                if inner_byte == 0x28:
                    inner, index = _pdf_literal(content, index)
                    pending.append(_pdf_decode(_pdf_unescape(inner)))
                elif inner_byte == 0x3C and content[index + 1:index + 2] != b"<":
                    text, index = _pdf_hex(content, index)
                    if text is not None:
                        pending.append(text)
                else:
                    index += 1
            index += 1  # past ] (or EOF)
        elif byte == 0x3C and content[index + 1:index + 2] != b"<":
            text, index = _pdf_hex(content, index)
            pending = [text] if text is not None else []
        elif byte in b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'\"":
            end = index
            while end < size and content[end] in \
                    b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz'\"*":
                end += 1
            if content[index:end] in _PDF_SHOW_OPS and pending:
                pieces.extend(pending)
                pieces.append(" ")
                pending = []
            index = end
        else:
            index += 1
    return pieces


def _extract_pdf(raw, deadline):
    """Bounded text-layer subset; no OCR, no encrypted/scanned PDFs."""
    if not raw.startswith(b"%PDF-"):
        raise KnowledgeError("parse_error")
    if b"/Encrypt" in raw:
        raise KnowledgeError("encrypted_pdf")
    budget = _Budget()
    page = 0
    total_content = 0
    for stream in _pdf_streams(raw):
        _check_deadline(deadline)
        try:
            content = zlib.decompressobj().decompress(
                stream, MAX_PDF_STREAM_BYTES + 1)
            if len(content) > MAX_PDF_STREAM_BYTES:
                raise KnowledgeError("too_large")
        except zlib.error:
            content = stream  # possibly an uncompressed content stream
        total_content += len(content)
        if total_content > MAX_PDF_STREAM_BYTES * 4:
            raise KnowledgeError("too_large")
        text = " ".join("".join(_pdf_pieces(content, deadline)).split())
        if text:
            page += 1
            budget.add(f"p.{page}", text)
    if not budget.segments:
        raise KnowledgeError("pdf_no_text")
    return budget.segments


def extract_document(name, raw, deadline=None):
    """Parse one document into located segments or raise KnowledgeError."""
    if deadline is None:
        deadline = time.monotonic() + PARSE_DEADLINE_SECONDS
    suffix = Path(name).suffix.lower()
    if suffix in TEXT_EXTENSIONS:
        return _bounded_segments([("", _decode_text(raw))])
    if suffix == ".csv":
        return _extract_csv(raw, deadline)
    if suffix == ".docx":
        return _extract_docx(raw, deadline)
    if suffix == ".xlsx":
        return _extract_xlsx(raw, deadline)
    if suffix == ".pdf":
        return _extract_pdf(raw, deadline)
    raise KnowledgeError("parse_error")


def read_document(root, name, size):
    """Read + parse one indexed file; KnowledgeError/OSError on failure."""
    if Path(name).suffix.lower() in TEXT_EXTENSIONS:
        text = read_text(root, name, size)
        if text is None:
            raise KnowledgeError("unreadable")
        return _bounded_segments([("", text)])
    raw = _read_bytes(root, name, size)
    if raw is None:
        raise KnowledgeError("unreadable")
    return extract_document(name, raw)


def _chunk_spans(text):
    start = 0
    while start < len(text):
        end = min(len(text), start + 800)
        if end < len(text):
            paragraph = text.rfind("\n\n", start + 400, end)
            if paragraph >= 0:
                end = paragraph + 2
            else:
                # Prefer a line boundary over slicing a sentence/code line.
                newline = text.rfind("\n", start + 400, end)
                if newline >= 0:
                    end = newline + 1
        yield start, text[start:end]
        if end == len(text):
            break
        start = end - 120


def chunks(text):
    for _start, chunk in _chunk_spans(text):
        yield chunk


def _snippet(text, pos):
    start = max(0, pos - 80)
    return text[start:start + 320].strip()


def _location(segment, text, pos):
    if segment.location:
        return segment.location
    return f"L{text.count(chr(10), 0, pos) + 1}"


class KnowledgeIndex:
    def __init__(self, directory=PROFILE, vectors=None, semantic=False):
        self.vectors = vectors or VectorIndex(directory)
        self.semantic = semantic
        self.mode = "Keywords"
        self.last_stats = {}
        self.last_search_skipped = 0
        self.file = JsonFile(directory / "knowledge.json", {}, valid_index)
        self._needs_persist = False
        if not self.file.error:
            # In-memory migration/repair; persisted on the next
            # commit so a legacy or mirror-damaged file is never
            # rewritten just by opening the panel.
            normalized = _normalize(self.file.data)
            self._needs_persist = bool(self.file.data) \
                and normalized != self.file.data
            self.file.data = normalized

    # -- library management --------------------------------------------
    @property
    def _libraries(self):
        return self.file.data.get("libraries", [])

    @property
    def active_id(self):
        return self.file.data.get("active", "")

    def _active(self):
        for lib in self._libraries:
            if lib["id"] == self.active_id:
                return lib
        return _empty_library()

    @property
    def root(self):
        return self._active()["root"]

    @property
    def errors(self):
        return dict(self._active()["errors"])

    def libraries(self):
        return [dict(id=lib["id"], name=lib["name"], root=lib["root"],
                     count=len(lib["files"]),
                     active=lib["id"] == self.active_id)
                for lib in self._libraries]

    def has_root(self, scope="current"):
        if scope == "all":
            return any(lib["root"] for lib in self._libraries)
        return bool(self.root)

    def _commit(self, libraries, active):
        document = _document(copy.deepcopy(libraries), active)
        if document != self.file.data or self._needs_persist:
            self.file.commit(document)
            self._needs_persist = False

    def _checked_name(self, name, exclude_id=None):
        name = name.strip() if isinstance(name, str) else ""
        if not valid_text(name, 60) or any(ord(c) < 32 for c in name):
            raise ValueError("Invalid library name")
        if any(lib["name"].casefold() == name.casefold()
               and lib["id"] != exclude_id for lib in self._libraries):
            raise ValueError("A library with this name already exists")
        return name

    def create_library(self, name):
        if self.file.error:
            raise ValueError(self.file.error)
        if len(self._libraries) >= MAX_LIBRARIES:
            raise ValueError("Too many libraries")
        name = self._checked_name(name)
        lib_id = "lib-" + uuid.uuid4().hex[:8]
        while any(lib["id"] == lib_id for lib in self._libraries):
            lib_id = "lib-" + uuid.uuid4().hex[:8]
        libraries = copy.deepcopy(self._libraries)
        libraries.append(_empty_library(lib_id, name))
        self._commit(libraries, lib_id)
        return lib_id

    def rename_library(self, lib_id, name):
        if self.file.error:
            raise ValueError(self.file.error)
        name = self._checked_name(name, exclude_id=lib_id)
        libraries = copy.deepcopy(self._libraries)
        for lib in libraries:
            if lib["id"] == lib_id:
                lib["name"] = name
                self._commit(libraries, self.active_id)
                return
        raise ValueError("Unknown library")

    def select_library(self, lib_id):
        if self.file.error:
            raise ValueError(self.file.error)
        if lib_id not in {lib["id"] for lib in self._libraries}:
            raise ValueError("Unknown library")
        self._commit(self._libraries, lib_id)

    def delete_library(self, lib_id):
        if self.file.error:
            raise ValueError(self.file.error)
        if len(self._libraries) <= 1:
            raise ValueError("Cannot delete the last library")
        removed = [lib for lib in self._libraries if lib["id"] == lib_id]
        if not removed:
            raise ValueError("Unknown library")
        libraries = [lib for lib in copy.deepcopy(self._libraries)
                     if lib["id"] != lib_id]
        active = self.active_id
        if active == lib_id:
            active = libraries[0]["id"]
        self._commit(libraries, active)
        # Drop cached vectors for the removed library unless another
        # library still indexes the same folder.
        gone = removed[0]
        if gone["root"] and all(lib["root"] != gone["root"]
                                for lib in libraries):
            prefixes = {digest(str(Path(gone["root"]) / name))
                        for name in gone["files"]}
            try:
                cache = self.vectors.file
                keep = [r for r in cache.data if r["kind"] != "chunk"
                        or r["id"].partition(":")[0] not in prefixes]
                if len(keep) != len(cache.data):
                    cache.commit(keep)
            except (OSError, ValueError):
                pass

    # -- indexing --------------------------------------------------------
    def _root(self, lib=None):
        lib = lib or self._active()
        root = Path(lib["root"])
        if not lib["root"] or not visible(root):
            raise ValueError("Select a folder again")
        # Legacy indexes may store a non-canonical spelling (Windows
        # 8.3 short names, case differences); resolve it instead of
        # demanding byte equality, while still refusing a root that
        # is itself a link/reparse point (visible() above) and
        # requiring the resolved target to be a visible directory.
        resolved = root.resolve(strict=True)
        if not visible(resolved) or not resolved.is_dir():
            raise ValueError("Select a folder again")
        return resolved

    def rebuild(self, folder=None, cancelled=lambda: False, progress=None):
        """Incrementally (re)index the active library.

        Files whose size+mtime are unchanged are not re-read; files
        whose mtime moved but whose extracted-text hash is identical
        keep their cached vectors. Deleted/unparseable files drop out.
        ``progress(done, total)`` reports real candidate counts.
        Returns the stats dict (also kept as ``last_stats``), or None
        when cancelled (previous index preserved).
        """
        if self.file.error:
            raise ValueError(self.file.error)
        active = self._active()
        if folder is None:
            root = self._root(active)
        else:
            selected = Path(folder)
            if selected.drive.startswith("\\\\") or not visible(selected):
                raise ValueError("Select a local folder without links")
            root = selected.resolve(strict=True)
            if root.drive.startswith("\\\\") or not visible(root):
                raise ValueError("Select a local folder without links")
        if not root.is_dir():
            raise NotADirectoryError(str(root))
        same_root = str(root) == active["root"]
        if not same_root and active["root"]:
            try:
                same_root = Path(active["root"]).resolve(strict=True) == root
            except (OSError, RuntimeError):
                same_root = False
        previous = active if same_root else _empty_library()
        candidates, errors = [], {}
        scan_errors = 0  # unreadable subdirectories/items (no file key)
        total = visited = 0
        limited = False
        pending = [root]
        while pending and visited < MAX_VISITS and len(candidates) < MAX_FILES:
            directory = pending.pop()
            try:
                if not visible(directory) \
                        or not directory.resolve(strict=True).is_relative_to(root):
                    continue
                with os.scandir(directory) as items:
                    for item in items:
                        if cancelled():
                            return None
                        if visited >= MAX_VISITS or len(candidates) >= MAX_FILES:
                            limited = True
                            break
                        visited += 1
                        if item.name.startswith("."):
                            continue
                        path = Path(item.path)
                        try:
                            info = visible(path)
                            if not info:
                                continue
                            if stat.S_ISDIR(info.st_mode):
                                pending.append(path)
                            elif stat.S_ISREG(info.st_mode):
                                name = str(path.relative_to(root))
                                if info.st_nlink != 1 or not safe_relative(name):
                                    continue
                                size = info.st_size
                                if size > file_limit(name):
                                    if len(errors) < MAX_FILES:
                                        errors[name] = "too_large"
                                    continue
                                if total + size > MAX_BYTES:
                                    limited = True
                                    continue
                                candidates.append((name, size, info.st_mtime_ns))
                                total += size
                        except (OSError, RuntimeError):
                            scan_errors += 1
                            continue
            except (OSError, RuntimeError):
                if directory == root:
                    raise
                # A permission-denied subdirectory must not look
                # like an empty one: count it in stats errors.
                scan_errors += 1
        files, mtimes, hashes = {}, {}, {}
        stats = dict(scanned=len(candidates), added=0, updated=0,
                     unchanged=0, removed=0, skipped=0, errors=0)
        unchanged_names = set()
        for done, (name, size, mtime) in enumerate(candidates, 1):
            if cancelled():
                return None
            if progress is not None:
                try:
                    progress(done - 1, len(candidates))
                except Exception:
                    pass
            if previous["files"].get(name) == size \
                    and previous["mtimes"].get(name) == mtime:
                files[name], mtimes[name] = size, mtime
                if name in previous["hashes"]:
                    hashes[name] = previous["hashes"][name]
                unchanged_names.add(name)
                stats["unchanged"] += 1
                continue
            try:
                segments = read_document(root, name, size)
            except KnowledgeError as exc:
                if len(errors) < MAX_FILES:
                    errors[name] = exc.code
                stats["skipped"] += 1
                continue
            except (OSError, UnicodeError, RuntimeError):
                if len(errors) < MAX_FILES:
                    errors[name] = "parse_error"
                stats["skipped"] += 1
                continue
            text_hash = hashlib.sha256(
                "\n".join(seg.text for seg in segments).encode()).hexdigest()
            files[name], mtimes[name], hashes[name] = size, mtime, text_hash
            if name not in previous["files"]:
                stats["added"] += 1
            elif previous["hashes"].get(name) == text_hash:
                unchanged_names.add(name)
                stats["unchanged"] += 1
            else:
                stats["updated"] += 1
        if cancelled():
            return None
        if progress is not None:
            try:
                progress(len(candidates), len(candidates))
            except Exception:
                pass
        stats["removed"] = len(set(previous["files"]) - set(files))
        stats["errors"] = len(errors) + scan_errors
        stats["skipped"] += scan_errors
        updated = dict(active, root=str(root), files=files, mtimes=mtimes,
                       hashes=hashes, errors=errors,
                       limited=limited or bool(pending))
        libraries = [updated if lib["id"] == active["id"] else lib
                     for lib in self._libraries]
        if (_document(copy.deepcopy(libraries), self.active_id) != self.file.data
                or self._needs_persist) and not cancelled():
            # Prune cached vectors of changed/removed files in this
            # library; other libraries keep theirs.
            prefixes = {digest(str(root / name)) for name in unchanged_names}
            for lib in libraries:
                if lib["id"] != active["id"] and lib["root"]:
                    prefixes.update(digest(str(Path(lib["root"]) / name))
                                    for name in lib["files"])
            # Commit the index first: if vector pruning then fails,
            # stale vectors are ignored by search (files no longer
            # listed), whereas pruning first and failing the index
            # commit would destroy vectors for the still-live index.
            self._commit(libraries, self.active_id)
            cache = self.vectors.file
            keep = [r for r in cache.data if r["kind"] != "chunk"
                    or r["id"].partition(":")[0] in prefixes]
            if len(keep) != len(cache.data):
                try:
                    cache.commit(keep)
                except (OSError, ValueError):
                    pass
        self.last_stats = stats
        return stats

    # -- search ----------------------------------------------------------
    def search(self, query, cancelled=lambda: False, scope="current"):
        if scope not in ("current", "all"):
            raise ValueError("Unknown search scope")
        terms = list(dict.fromkeys(
            term.strip(".,;:!?()[]{}\"'`，。；：！？、") for term in query[:256].lower().split()
        ))[:8]
        terms = [term for term in terms if term]
        self.last_search_skipped = 0
        if not terms:
            return []
        if scope == "all":
            libraries = [lib for lib in self._libraries if lib["root"]]
        else:
            libraries = [self._active()] if self.root else []
        if not libraries:
            return []
        self.mode = "Keywords"
        self.last_search_skipped = 0
        results, texts, metas = [], {}, []
        for lib in libraries:
            try:
                root = self._root(lib)
            except (OSError, ValueError, RuntimeError):
                if scope == "current":
                    raise ValueError("Select a folder again") from None
                # A broken library must not hide the others, but it
                # must not vanish silently either: count every file
                # it would have contributed as skipped.
                self.last_search_skipped += max(1, len(lib["files"]))
                continue
            for name, size in lib["files"].items():
                if cancelled():
                    return []
                try:
                    segments = read_document(root, name, size)
                except (OSError, UnicodeError, RuntimeError, KnowledgeError):
                    # Counted and surfaced by the panel; a file that
                    # became unreadable must not look like "no match".
                    self.last_search_skipped += 1
                    continue
                if not any(seg.text.strip() for seg in segments):
                    continue
                if len(texts) < LIMITS["chunk"]:
                    prefix = digest(str(root / name))
                    index = 0
                    for segment in segments:
                        for start, chunk in _chunk_spans(segment.text):
                            if len(texts) >= LIMITS["chunk"]:
                                break
                            if chunk.strip():
                                # Two libraries can index the same file;
                                # the chunk key then repeats. Keep texts
                                # and metas in lockstep (skip the dup)
                                # or zip() would pair later chunks with
                                # the wrong file/library citation.
                                key = f"{prefix}:{index}"
                                index += 1
                                if key in texts:
                                    continue
                                line = segment.text.count("\n", 0, start) + 1
                                texts[key] = chunk
                                metas.append((lib["id"], lib["name"], name,
                                              segment.location, line))
                best = None
                for segment in segments:
                    lower = segment.text.lower()
                    hits = [lower.find(t) for t in terms]
                    positions = [pos for pos in hits if pos >= 0]
                    if not positions:
                        continue
                    occurrences = sum(min(5, lower.count(t)) for t in terms)
                    rank = (len(positions), occurrences)
                    if best is None or rank > best[0]:
                        pos = min(positions)
                        best = (rank, _snippet(segment.text, pos),
                                _location(segment, segment.text, pos))
                if best is not None:
                    results.append((best[0], lib["id"], name,
                                    Hit(name, best[1], best[2], lib["name"])))
        results.sort(key=lambda hit: (tuple(-n for n in hit[0]), hit[2], hit[1]))
        literal = [hit for _rank, _lib, _name, hit in results]
        if cancelled():
            return []
        if not self.semantic and literal:
            return literal[:30]

        def documents():
            for text in texts.values():
                if cancelled():
                    return
                yield tokens(text)

        # TF-IDF keyword scores always run; with an embedding model the
        # vector ranker blends them 70% vector / 30% keyword (see
        # HYBRID_*_WEIGHT). Without literal hits this is also the CJK
        # fallback, since whitespace terms rarely match verbatim.
        scores = lexical(tokens(query[:256]), documents())
        if cancelled():
            return []
        if self.semantic:
            # Libraries outside the search scope keep their cached
            # vectors; only in-scope chunks are pruned to current text.
            in_scope = {lib["id"] for lib in libraries}
            keep = {digest(str(Path(lib["root"]) / name))
                    for lib in self._libraries
                    if lib["id"] not in in_scope and lib["root"]
                    for name in lib["files"]}
            try:
                self.vectors.prune("chunk", texts, keep)
            except (OSError, ValueError):
                # A failed cache write must not hide literal matches.
                return literal[:30]
            scores = self.vectors.rank("chunk", query[:256], texts, scores, cancelled)
            if cancelled():
                return []
            self.mode = self.vectors.mode
        best = {}
        wanted = [t for t in tokens(query[:256]) if len(t) >= 2] or terms
        ranked = sorted(zip(scores, metas, texts.values()),
                        key=lambda item: item[0], reverse=True)
        for score, meta, text in ranked:
            if score <= 0:
                break
            lib_id, lib_name, name, location, line = meta
            if (lib_id, name) in best:
                continue
            lower = text.lower()
            pos = min((i for t in wanted if (i := lower.find(t)) >= 0), default=0)
            if not location:
                location = f"L{line + text.count(chr(10), 0, pos)}"
            best[(lib_id, name)] = Hit(name, _snippet(text, pos),
                                       location, lib_name)
            if len(best) == 30:
                break
        hits = list(best.values())
        seen = {(hit.library, hit.name) for hit in hits}
        for hit in literal:
            if (hit.library, hit.name) not in seen:
                hits.append(hit)
                seen.add((hit.library, hit.name))
        return hits[:30]
