"""User-initiated, bounded local folder index and literal keyword search."""
import os
import re
import stat
from pathlib import Path

from embeddings import VectorIndex, LIMITS, digest, lexical
from memory import tokens
from storage import JsonFile, PROFILE, REPARSE_POINT, valid_text

EXTENSIONS = {".txt", ".md", ".py", ".json", ".csv"}
MAX_FILE = 256 * 1024
MAX_BYTES = 16 * 1024 * 1024
MAX_FILES = 1000
MAX_VISITS = 20000
BINARY = re.compile(rb"[\x00-\x08\x0b\x0e-\x1f]")


def safe_relative(name):
    if not valid_text(name, 4096) or "\0" in name or (os.name != "nt" and "\\" in name):
        return False
    p = Path(name)
    return (not p.anchor and str(p) == name and p.suffix.lower() in EXTENSIONS
            and all(not part.startswith(".") and ":" not in part for part in p.parts))


def valid_index(data):
    if not (isinstance(data, dict) and valid_text(data.get("root"), 4096)
            and "\0" not in data["root"] and Path(data["root"]).is_absolute()
            and not Path(data["root"]).drive.startswith("\\\\")
            and ".." not in Path(data["root"]).parts and type(data.get("limited")) is bool
            and isinstance(data.get("files"), dict) and len(data["files"]) <= MAX_FILES):
        return False
    if "mtimes" in data:
        times = data["mtimes"]
        if (not isinstance(times, dict) or times.keys() != data["files"].keys()
                or any(type(t) is not int for t in times.values())):
            return False
    total = 0
    for name, size in data["files"].items():
        if not safe_relative(name) or type(size) is not int or not 0 <= size <= MAX_FILE:
            return False
        total += size
    return total <= MAX_BYTES


def visible(path):
    info = path.lstat()
    blocked = getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 0x2) | REPARSE_POINT
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & blocked:
        return None
    return info


def read_text(root, name, size):
    # Recheck every component on search, including after an index reload.
    if not safe_relative(name):
        return None
    path = root
    for part in Path(name).parts:
        path = path / part
        info = visible(path)
        if info is None:
            return None
    if not stat.S_ISREG(info.st_mode) or info.st_size != size or size > MAX_FILE:
        return None
    if not path.resolve(strict=True).is_relative_to(root):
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
                or opened.st_nlink != 1 or not path.resolve(strict=True).is_relative_to(root)):
            return None
        raw = stream.read(size + 1)
    if len(raw) != size or BINARY.search(raw):
        return None
    return raw.decode("utf-8-sig")


def chunks(text):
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
        yield text[start:end]
        if end == len(text):
            break
        start = end - 120


class KnowledgeIndex:
    def __init__(self, directory=PROFILE, vectors=None, semantic=False):
        self.vectors = vectors or VectorIndex(directory)
        self.semantic = semantic
        self.mode = "Keywords"
        self.file = JsonFile(directory / "knowledge.json", {}, valid_index)

    @property
    def root(self):
        return self.file.data.get("root", "")

    def _root(self):
        root = Path(self.root)
        if (not self.root or not visible(root) or root.resolve(strict=True) != root
                or not root.is_dir()):
            raise ValueError("Select a folder again")
        return root

    def rebuild(self, folder=None, cancelled=lambda: False):
        if self.file.error:
            raise ValueError(self.file.error)
        if folder is None:
            root = self._root()
        else:
            selected = Path(folder)
            if selected.drive.startswith("\\\\") or not visible(selected):
                raise ValueError("Select a local folder without links")
            root = selected.resolve(strict=True)
            if root.drive.startswith("\\\\") or not visible(root):
                raise ValueError("Select a local folder without links")
        if not root.is_dir():
            raise NotADirectoryError(str(root))
        files, mtimes = {}, {}
        previous = self.file.data if str(root) == self.root else {}
        total = visited = 0
        limited = False
        pending = [root]
        while pending and visited < MAX_VISITS and len(files) < MAX_FILES:
            directory = pending.pop()
            try:
                if not visible(directory) or not directory.resolve(strict=True).is_relative_to(root):
                    continue
                with os.scandir(directory) as items:
                    for item in items:
                        if cancelled():
                            return
                        if visited >= MAX_VISITS or len(files) >= MAX_FILES:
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
                                size = info.st_size
                                if info.st_nlink != 1 or not safe_relative(name) or size > MAX_FILE:
                                    continue
                                if total + size > MAX_BYTES:
                                    limited = True
                                    continue
                                unchanged = (previous.get("files", {}).get(name) == size
                                             and previous.get("mtimes", {}).get(name) == info.st_mtime_ns)
                                if unchanged or read_text(root, name, size) is not None:
                                    mtimes[name] = info.st_mtime_ns
                                    files[name] = size
                                    total += size
                        except (OSError, UnicodeError, RuntimeError):
                            continue
            except (OSError, RuntimeError):
                if directory == root:
                    raise
        if not cancelled():
            if previous.get("mtimes") != mtimes or previous.get("files") != files:
                prefixes = {digest(str(root / name)) for name in files
                            if previous.get("mtimes", {}).get(name) == mtimes[name]
                            and previous.get("files", {}).get(name) == files[name]}
                cache = self.vectors.file
                keep = [r for r in cache.data if r["kind"] != "chunk"
                        or r["id"].partition(":")[0] in prefixes]
                if len(keep) != len(cache.data):
                    cache.commit(keep)
            updated = dict(root=str(root), files=files, mtimes=mtimes,
                           limited=limited or bool(pending))
            if updated != self.file.data and not cancelled():
                self.file.commit(updated)

    def search(self, query, cancelled=lambda: False):
        terms = list(dict.fromkeys(
            term.strip(".,;:!?()[]{}\"'`，。；：！？、") for term in query[:256].lower().split()
        ))[:8]
        terms = [term for term in terms if term]
        if not terms or not self.root:
            return []
        root = self._root()
        self.mode = "Keywords"
        results, texts, names = [], {}, []
        for name, size in self.file.data["files"].items():
            if cancelled():
                return []
            try:
                text = read_text(root, name, size)
            except (OSError, UnicodeError, RuntimeError):
                continue
            if not text:
                continue
            if len(texts) < LIMITS["chunk"]:
                prefix = digest(str(root / name))
                for i, chunk in enumerate(chunks(text)):
                    if len(texts) >= LIMITS["chunk"]:
                        break
                    if chunk.strip():
                        texts[f"{prefix}:{i}"] = chunk
                        names.append(name)
            lower = text.lower()
            hits = [lower.find(t) for t in terms]
            positions = [pos for pos in hits if pos >= 0]
            if positions:
                start = max(0, min(positions) - 80)
                snippet = text[start:start+320].strip()
                # Distinct terms first, then capped occurrence count so a
                # file mentioning the topic repeatedly outranks a passing
                # mention without keyword stuffing dominating.
                occurrences = sum(min(5, lower.count(t)) for t in terms)
                results.append(((len(positions), occurrences), name, snippet))
        results.sort(key=lambda hit: (tuple(-n for n in hit[0]), hit[1]))
        literal = [(name, snippet) for _, name, snippet in results]
        if cancelled():
            return []
        if not self.semantic:
            if literal:
                return literal[:30]
            # Literal search needs whitespace-separated terms, so a natural
            # CJK query ("本地模型怎么选") matches nothing verbatim. Fall
            # back to the same TF-IDF chunk ranking hybrid mode uses,
            # without needing an embedding model.
            def documents():
                for text in texts.values():
                    if cancelled():
                        return
                    yield tokens(text)

            scores = lexical(tokens(query[:256]), documents())
            if cancelled():
                return []
            best = {}
            for score, name, text in sorted(zip(scores, names, texts.values()),
                                            reverse=True):
                if score > 0 and name not in best:
                    lower = text.lower()
                    pos = min((i for t in tokens(query[:256]) if len(t) >= 2
                               and (i := lower.find(t)) >= 0), default=0)
                    start = max(0, pos - 80)
                    best[name] = text[start:start+320].strip()
                    if len(best) == 30:
                        break
            return list(best.items())
        try:
            self.vectors.prune("chunk", texts)
        except (OSError, ValueError):
            # A failed cache write must not hide literal matches or send more data.
            return literal[:30]
        def documents():
            for text in texts.values():
                if cancelled():
                    return
                yield tokens(text)

        scores = lexical(tokens(query[:256]), documents())
        if cancelled():
            return []
        scores = self.vectors.rank("chunk", query[:256], texts, scores, cancelled)
        if cancelled():
            return []
        self.mode = self.vectors.mode
        best = {}
        for score, name, text in sorted(zip(scores, names, texts.values()), reverse=True):
            if score > 0 and name not in best:
                lower = text.lower()
                pos = min((i for term in terms if (i := lower.find(term)) >= 0), default=0)
                start = max(0, pos - 80)
                best[name] = text[start:start+320].strip()
                if len(best) == 30:
                    return list(best.items())
        for name, snippet in literal:
            best.setdefault(name, snippet)
        return list(best.items())[:30]
