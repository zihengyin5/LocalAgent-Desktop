"""Shared, standard-library-only JSON persistence for the local profile.

Profile files are encrypted at rest with Windows DPAPI (per-user)
when available; elsewhere owner-only permissions apply. Legacy
plaintext files are read transparently and re-encrypted on next write
on Windows.

MAX_JSON bounds the logical (plaintext) document. A DPAPI envelope on
disk is larger -- base64 expansion plus DPAPI's fixed header/MAC -- so
the file itself is bounded by _disk_limit(MAX_JSON) instead, and
read_json enforces both bounds. Anything reading a profile file must
go through read_json/JsonFile, never raw json.loads on the file bytes.
"""
import base64
import copy
import json
import math
import os
import stat
import tempfile
import threading
from pathlib import Path

MAX_JSON = 32 * 1024 * 1024
_ENVELOPE = "__localagent_dpapi_v1__"


def _disk_limit(limit):
    """On-disk cap for a DPAPI envelope holding `limit` plaintext bytes.

    Base64 expands the DPAPI blob by 4/3 and DPAPI adds a fixed
    header/MAC of a few hundred bytes, so an envelope is always larger
    than its plaintext -- for a tiny plaintext, several times larger.
    2x plus a fixed allowance covers that with margin while staying a
    hard cap on what read_json will load and parse.
    """
    return 2 * limit + 4096


class JsonTooLarge(ValueError):
    """History/profile JSON exceeds MAX_JSON (distinct from disk errors)."""


def _dpapi(data, protect):
    """Windows DPAPI via ctypes; returns None when unavailable."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    src = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    dst = Blob()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(dst)):
        raise OSError("DPAPI operation failed")
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(dst.pbData)


def _maybe_unwrap(value):
    if isinstance(value, dict) and set(value) == {_ENVELOPE}:
        encoded = value[_ENVELOPE]
        if not isinstance(encoded, str):
            raise ValueError("Invalid encrypted profile")
        raw = base64.b64decode(encoded, validate=True)
        plain = _dpapi(raw, False)
        if plain is None:
            raise ValueError("Encrypted profile requires Windows DPAPI")
        if len(plain) > MAX_JSON:
            raise JsonTooLarge("File too large")
        return decode_json(plain)
    return value


PROFILE = Path.home() / ".localagent-desktop"
REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def regular_file_info(path):
    """Check each component without resolving symlinks or Windows junctions."""
    path = Path(path).absolute()
    for component in (*reversed(path.parents), path):
        info = component.lstat()
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & REPARSE_POINT):
            raise ValueError("Links and reparse points are not allowed")
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Regular files only")
    return info


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return result


def _finite_number(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON number")
    return number


def decode_json(raw):
    """One strict decoder for profile files, network records and nested JSON."""
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf8")
    elif isinstance(raw, str):
        raw.encode("utf8")
    if not isinstance(raw, str):
        raise ValueError("Expected UTF-8 JSON")
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object,
                           parse_constant=_finite_number, parse_float=_finite_number)
        # Python accepts isolated escaped UTF-16 surrogates. Qt and UTF-8 do not.
        if "\\ud" in raw or "\\uD" in raw:
            json.dumps(value, ensure_ascii=False).encode("utf8")
        return value
    except RecursionError:
        raise ValueError("JSON nested too deeply") from None


def read_json(path):
    """Bound both the initial size and the actual read if a file changes."""
    if ".." in Path(path).parts:
        raise ValueError("Parent traversal in profile path")
    info = regular_file_info(path)
    if info.st_size > _disk_limit(MAX_JSON):
        raise JsonTooLarge("File too large")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    if os.name == "posix":
        flags |= os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as handle:
        opened = os.fstat(handle.fileno())
        if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                or not os.path.samestat(info, opened)):
            raise ValueError("Unsafe or replaced profile file")
        raw = handle.read(info.st_size + 1)
    if len(raw) != info.st_size:
        raise ValueError("Profile changed while reading")
    # Only an envelope may exceed MAX_JSON on disk (see _disk_limit);
    # reject oversized plaintext before parsing it. A file that merely
    # starts like an envelope is re-checked after parsing, and the
    # decrypted plaintext is bounded in _maybe_unwrap.
    head = raw[:128]
    envelope = head.lstrip().startswith(b"{") and _ENVELOPE.encode() in head
    if len(raw) > MAX_JSON and not envelope:
        raise JsonTooLarge("File too large")
    value = decode_json(raw)
    if isinstance(value, dict) and set(value) == {_ENVELOPE}:
        return _maybe_unwrap(value)
    if len(raw) > MAX_JSON:
        raise JsonTooLarge("File too large")
    return value


class _LimitedWriter:
    """Enforce the byte limit on the temporary file, including multibyte text."""

    def __init__(self, handle, limit):
        self.handle = handle
        self.limit = limit
        self.remaining = limit

    def write(self, text):
        data = text.encode("utf8")
        if len(data) > self.remaining:
            raise JsonTooLarge(f"File too large (limit {self.limit:,} bytes)")
        self.remaining -= len(data)
        self.handle.write(data)


def _check_parent_chain(path):
    """Existing ancestors must not be links/junctions (read_json parity).

    Without this, a planted symlink as the profile directory would
    silently redirect every write (chat history, MCP secrets) elsewhere
    while reads of the same path fail closed.
    """
    for component in reversed(Path(path).absolute().parents):
        try:
            info = component.lstat()
        except FileNotFoundError:
            continue
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & REPARSE_POINT):
            raise ValueError("Links and reparse points are not allowed")
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("Profile parent is not a directory")


def write_json(path, data, limit=None, encrypt=False):
    """Publish the new file only after the complete document was written."""
    path = Path(path)
    if ".." in path.parts:
        raise ValueError("Parent traversal in profile path")
    if limit is None:
        limit = MAX_JSON
    _check_parent_chain(path)
    try:
        if regular_file_info(path).st_nlink != 1:
            raise ValueError("Linked profile file")
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _check_parent_chain(path)
    handle = tempfile.NamedTemporaryFile(
        dir=path.parent, mode="wb", delete=False
    )
    tmp = Path(handle.name)
    try:
        with handle:
            if encrypt:
                # `limit` bounds the logical document; the envelope on
                # disk may exceed it up to _disk_limit(limit), which is
                # exactly what read_json accepts. DPAPI failure raises
                # (never silently fall back to plaintext on Windows);
                # _dpapi returns None only where DPAPI is unavailable.
                raw = json.dumps(data, ensure_ascii=False, allow_nan=False,
                                 separators=(",", ":")).encode("utf8")
                if len(raw) > limit:
                    raise JsonTooLarge(f"File too large (limit {limit:,} bytes)")
                protected = _dpapi(raw, True)
                if protected is None:
                    # No DPAPI here: plaintext, same writer/limit as
                    # the unencrypted path below.
                    json.dump(data, _LimitedWriter(handle, limit),
                              ensure_ascii=False, allow_nan=False,
                              separators=(",", ":"))
                else:
                    payload = {_ENVELOPE: base64.b64encode(protected).decode("ascii")}
                    json.dump(payload, _LimitedWriter(handle, _disk_limit(limit)),
                              ensure_ascii=False, allow_nan=False,
                              separators=(",", ":"))
            else:
                json.dump(data, _LimitedWriter(handle, limit),
                          ensure_ascii=False, allow_nan=False,
                          separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == "posix":
            os.chmod(tmp, 0o600)
        tmp.replace(path)
        if os.name == "posix":
            # Make the rename itself durable across a crash/power loss.
            fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    finally:
        tmp.unlink(missing_ok=True)


def valid_text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        return False
    try:
        value.encode("utf8")
    except UnicodeError:
        return False
    return True


class JsonFile:
    """Unreadable or malformed files stay untouched until repaired and reopened."""

    def __init__(self, path, default, validate):
        self.path = Path(path)
        self.validate = validate
        self._lock = threading.Lock()
        self.data = default
        self.error = ""
        try:
            data = read_json(self.path)
            if not validate(data):
                raise ValueError("Invalid data")
            self.data = data
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, OverflowError, RecursionError) as exc:
            self.error = f"{self.path.name}: {exc}"

    def commit(self, data):
        # Serialise writers (e.g. vector cache from a worker thread vs a
        # prune on the UI thread) so files never interleave.
        with self._lock:
            if self.error:
                raise ValueError(self.error)
            if not self.validate(data):
                raise ValueError("Invalid data")
            write_json(self.path, data, MAX_JSON, encrypt=True)
            # Snapshot: later caller mutation must not silently diverge the
            # in-memory state from what is on disk.
            self.data = copy.deepcopy(data)
