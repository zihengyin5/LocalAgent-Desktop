"""Shared, standard-library-only JSON persistence for the local profile.

Profile files are encrypted at rest with Windows DPAPI (per-user)
when available; elsewhere owner-only permissions apply. Legacy
plaintext files are read transparently and re-encrypted on next write
on Windows.
"""
import base64
import copy
import json
import math
import os
import stat
import tempfile
import threading
import time
from pathlib import Path

MAX_JSON = 32 * 1024 * 1024
# On-disk cap: a DPAPI+base64 envelope of a MAX_JSON plaintext is
# larger than MAX_JSON, so the file cap must exceed the plaintext
# cap or a successfully written profile could never be read back.
def _disk_limit(limit):
    """On-disk cap for an envelope of a `limit`-byte plaintext."""
    return limit * 2 + 4096


MAX_FILE_BYTES = _disk_limit(MAX_JSON)
_WINDOWS = os.name == "nt"
_ENVELOPE = "__localagent_dpapi_v1__"
_ENVELOPE_V2 = "__localagent_dpapi_v2__"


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
    if not fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(dst)):  # CRYPTPROTECT_UI_FORBIDDEN
        raise OSError("DPAPI operation failed")
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(dst.pbData)


def _maybe_unwrap(value, purpose=""):
    if isinstance(value, dict) and set(value) in ({_ENVELOPE}, {_ENVELOPE_V2}):
        version2 = set(value) == {_ENVELOPE_V2}
        encoded = value[_ENVELOPE_V2 if version2 else _ENVELOPE]
        if not isinstance(encoded, str):
            raise ValueError("Invalid encrypted profile envelope")
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError):
            raise ValueError("Invalid encrypted profile envelope") from None
        plain = _dpapi(raw, False)
        if plain is None:
            raise ValueError("Encrypted profile requires Windows DPAPI")
        if len(plain) > MAX_JSON:
            raise JsonTooLarge("Decrypted profile too large")
        data = decode_json(plain)
        if version2:
            # Purpose-bound envelope: a file transplanted from
            # another profile slot (e.g. old memory over MCP
            # secrets) must not decrypt into the wrong place.
            if not isinstance(data, dict) or data.get("purpose") != purpose \
                    or set(data) != {"purpose", "data"}:
                raise ValueError("Encrypted profile purpose mismatch")
            return data["data"]
        return data
    return value


class JsonTooLarge(ValueError):
    """History/profile JSON exceeds MAX_JSON (distinct from disk errors)."""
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
    return _read_json(path)[0]


def read_json_envelope(path):
    """(value, envelope_version) for callers that migrate legacy files."""
    return _read_json(path)


def note_migration(path, message):
    _note_migration(path, message)


def _read_json(path):
    """Bound both the initial size and the actual read if a file changes.

    Returns (value, envelope_version): 0 for legacy plaintext,
    1/2 for the DPAPI envelope versions, so callers can migrate
    anything that is not the current purpose-bound v2 form.
    """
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
    value = decode_json(raw)
    if not (isinstance(value, dict) and set(value) in ({_ENVELOPE}, {_ENVELOPE_V2})) \
            and len(raw) > MAX_JSON:
        raise JsonTooLarge("File too large")
    envelope = 0
    if isinstance(value, dict):
        if set(value) == {_ENVELOPE_V2}:
            envelope = 2
        elif set(value) == {_ENVELOPE}:
            envelope = 1
    return _maybe_unwrap(value, Path(path).name), envelope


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
    if not 0 < limit <= MAX_JSON:
        # A larger limit would write a file read_json refuses.
        raise ValueError("Invalid JSON size limit")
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
            payload = data
            if encrypt:
                raw = json.dumps({"purpose": path.name, "data": data},
                                 ensure_ascii=False, allow_nan=False,
                                 separators=(",", ":")).encode("utf8")
                if len(raw) > limit:
                    raise JsonTooLarge(f"File too large (limit {limit:,} bytes)")
                # DPAPI on Windows; None elsewhere means plaintext
                # with owner-only permissions. A DPAPI failure on
                # Windows raises, never silently downgrades.
                encrypted = _dpapi(raw, True)
                if encrypted is not None:
                    payload = {_ENVELOPE_V2: base64.b64encode(encrypted).decode("ascii")}
            json.dump(payload, _LimitedWriter(
                handle, _disk_limit(limit) if payload is not data else limit),
                      ensure_ascii=False, allow_nan=False, separators=(",", ":"))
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


def quarantine(path):
    """Move a corrupt profile file aside, keeping its bytes.

    Returns the backup Path (``<name>.corrupt-<timestamp>-<pid>``,
    never overwriting an earlier backup), or None when the file is
    missing, not a plain regular file, or cannot be moved.  The
    caller then starts fresh instead of dead-ending on a file it
    can neither read nor overwrite; nothing is deleted."""
    path = Path(path)
    try:
        info = regular_file_info(path)
    except (OSError, ValueError):
        return None
    if info.st_nlink != 1:
        # A crash between link() and unlink() below leaves the
        # corrupt file and its backup as two names for one inode;
        # refusing forever (nlink != 1) deadlocks recovery.  When
        # exactly one sibling backup shares the inode, that is our
        # own interrupted move: complete it.  Any other link layout
        # is not ours to touch.
        if info.st_nlink == 2:
            try:
                twins = [
                    sibling for sibling in path.parent.glob(
                        path.name + ".corrupt-*")
                    if sibling != path
                    and (sibling.lstat().st_dev, sibling.lstat().st_ino)
                    == (info.st_dev, info.st_ino)
                    and stat.S_ISREG(sibling.lstat().st_mode)
                    and not stat.S_ISLNK(sibling.lstat().st_mode)]
            except OSError:
                twins = []
            if len(twins) == 1:
                try:
                    path.unlink()
                except OSError:
                    return None
                return twins[0]
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for suffix in range(100):
        backup = path.with_name(
            f"{path.name}.corrupt-{stamp}-{os.getpid()}"
            + (f"-{suffix}" if suffix else ""))
        try:
            # link+unlink refuses to overwrite an existing backup;
            # os.replace would silently clobber one.
            os.link(path, backup)
        except FileExistsError:
            continue
        except OSError:
            return None
        try:
            path.unlink()
        except OSError:
            backup.unlink(missing_ok=True)
            return None
        return backup
    return None


# Every JsonFile that failed its legacy-plaintext migration, keyed
# by path, so the UI summary covers all profile files (mcp.json
# with its secrets, knowledge, tasks, update, ...) instead of the
# few call sites that remembered to check.  A later successful
# commit for the same path clears its entry.
_MIGRATION_ERRORS = {}
_MIGRATION_LOCK = threading.Lock()


def migration_errors():
    """Current migration failures across all loaded JsonFiles."""
    with _MIGRATION_LOCK:
        return [message for _path, message in
                sorted(_MIGRATION_ERRORS.items())]


def _note_migration(path, message):
    with _MIGRATION_LOCK:
        if message:
            _MIGRATION_ERRORS[str(path)] = message
        else:
            _MIGRATION_ERRORS.pop(str(path), None)


class JsonFile:
    """Unreadable or malformed files stay untouched until repaired and reopened."""

    def __init__(self, path, default, validate):
        self.path = Path(path)
        self.validate = validate
        self._lock = threading.Lock()
        self.data = default
        self.error = ""
        # Legacy-plaintext migration failure (Windows DPAPI rewrite
        # or POSIX permission tightening).  Data still loads and
        # future commits retry encryption; the failure is surfaced
        # here instead of silently leaving plaintext at rest.
        self.migration_error = ""
        try:
            data, was_envelope = _read_json(self.path)
            if not validate(data):
                raise ValueError("Invalid data")
            self.data = data
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, OverflowError, RecursionError) as exc:
            self.error = f"{self.path.name}: {exc}"
        else:
            if was_envelope < 2:
                self._migrate_plaintext(was_envelope)
        if not self.migration_error:
            # Loaded clean (or missing): drop any stale entry an
            # earlier instance of this path left in the registry.
            _note_migration(self.path, "")

    def _migrate_plaintext(self, envelope=0):
        """Encrypt a legacy plaintext profile file at startup.

        A v1 envelope (no purpose binding) migrates the same way:
        it decrypts, then is rewritten as v2, so a transplanted
        old file cannot keep passing as another profile slot.

        Previously migration only happened on the next commit, so a
        file that is read but never rewritten (e.g. memory.json
        with no new memories) stayed plaintext forever on Windows.
        The rewrite goes through commit()/write_json: complete temp
        file, fsync, atomic replace -- on any failure the original
        plaintext file is untouched and no data is lost, and a
        DPAPI failure raises instead of downgrading.  Off Windows
        there is no DPAPI; the file stays plaintext JSON with
        owner-only 0600 permissions, tightened here if needed.
        """
        try:
            if _WINDOWS:
                self.commit(self.data)
            elif os.name == "posix" and not envelope:
                os.chmod(self.path, 0o600)
        except Exception as exc:  # surfaced, never silent
            self.migration_error = (
                f"{self.path.name}: {exc}" if str(exc)
                else f"{self.path.name}: {type(exc).__name__}")
            _note_migration(self.path, self.migration_error)

    def commit(self, data):
        # Serialise writers (e.g. vector cache from a worker thread vs a
        # prune on the UI thread) so files never interleave.
        with self._lock:
            if self.error:
                raise ValueError(self.error)
            # Snapshot first: a deepcopy failure must not leave the
            # disk updated while memory keeps the old state.
            snapshot = copy.deepcopy(data)
            if not self.validate(snapshot):
                raise ValueError("Invalid data")
            write_json(self.path, snapshot, MAX_JSON, encrypt=True)
            self.data = snapshot
            self.migration_error = ""
            _note_migration(self.path, "")
