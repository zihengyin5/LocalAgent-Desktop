"""User-initiated, bounded local folder index and literal keyword search."""
import os
import re
import stat
from pathlib import Path

from storage import JsonFile, PROFILE, valid_text

EXTENSIONS = {".txt", ".md", ".py", ".json", ".csv"}
MAX_FILE = 256 * 1024
MAX_BYTES = 16 * 1024 * 1024
MAX_FILES = 1000
MAX_VISITS = 20000
BINARY = re.compile(rb"[\x00-\x08\x0b\x0e-\x1f]")


def safe_relative(name):
    if not valid_text(name, 4096):
        return False
    p = Path(name)
    return (not p.anchor and p.suffix.lower() in EXTENSIONS
            and all(not part.startswith(".") and ":" not in part for part in p.parts))


def valid_index(data):
    if not (isinstance(data, dict) and valid_text(data.get("root"), 4096)
            and Path(data["root"]).is_absolute() and type(data.get("limited")) is bool
            and isinstance(data.get("files"), dict) and len(data["files"]) <= MAX_FILES):
        return False
    total = 0
    for name, size in data["files"].items():
        if not safe_relative(name) or type(size) is not int or not 0 <= size <= MAX_FILE:
            return False
        total += size
    return total <= MAX_BYTES


def visible(path):
    info = path.lstat()
    blocked = stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_REPARSE_POINT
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
    with path.open("rb") as stream:
        raw = stream.read(size + 1)
    if len(raw) != size or BINARY.search(raw):
        return None
    return raw.decode("utf-8-sig")


class KnowledgeIndex:
    def __init__(self, directory=PROFILE):
        self.file = JsonFile(directory / "knowledge.json", {}, valid_index)

    @property
    def root(self):
        return self.file.data.get("root", "")

    def _root(self):
        root = Path(self.root)
        if not self.root or root.resolve(strict=True) != root or not root.is_dir():
            raise ValueError("Select a folder again")
        return root

    def rebuild(self, folder=None, cancelled=lambda: False):
        root = self._root() if folder is None else Path(folder).resolve(strict=True)
        if not root.is_dir():
            raise NotADirectoryError(str(root))
        files = {}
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
                                if not safe_relative(name) or size > MAX_FILE:
                                    continue
                                if total + size > MAX_BYTES:
                                    limited = True
                                    continue
                                if read_text(root, name, size) is not None:
                                    files[name] = size
                                    total += size
                        except (OSError, UnicodeError, RuntimeError):
                            continue
            except (OSError, RuntimeError):
                if directory == root:
                    raise
        if not cancelled():
            # Persist only relative file names and sizes alongside the chosen root.
            self.file.commit(dict(root=str(root), files=files, limited=limited or bool(pending)))

    def search(self, query, cancelled=lambda: False):
        terms = list(dict.fromkeys(query[:256].lower().split()))[:8]
        if not terms or not self.root:
            return []
        root = self._root()
        results = []
        for name, size in self.file.data["files"].items():
            if cancelled():
                return []
            try:
                text = read_text(root, name, size)
            except (OSError, UnicodeError, RuntimeError):
                continue
            if not text:
                continue
            lower = text.lower()
            hits = [lower.find(t) for t in terms]
            positions = [pos for pos in hits if pos >= 0]
            if positions:
                start = max(0, min(positions) - 80)
                snippet = text[start:start+320].strip()
                results.append((len(positions), name, snippet))
        results.sort(key=lambda hit: (-hit[0], hit[1]))
        return [(name, snippet) for _, name, snippet in results[:30]]
