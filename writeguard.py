"""Guarded text-file writes for user-chosen export targets.

There is deliberately no model-facing file-write or terminal tool in
LocalAgent; the only writes to user files are exports the user picks
in a save dialog. Those still deserve the full treatment: a preview
diff before anything changes, a backup of the file being replaced,
an atomic publish (temp file + rename, so a failure never leaves a
half-written target), and one-click restore from the backup.

Path rules mirror core.read_file where they matter for a target the
user chose: no UNC paths, no alternate data streams, no ``..``
segments, and an existing target must be a plain single-link regular
file — a symlink/junction target is refused instead of followed, so
an export can never be redirected onto a different file. Parent
directories are the user's choice from the dialog and are not
second-guessed beyond existing and being a directory.
"""
import difflib
import hashlib
import os
import secrets
import stat
from datetime import datetime
from pathlib import Path, PureWindowsPath

MAX_PREVIEW_BYTES = 2 * 1024 * 1024
MAX_RESTORE_BYTES = 64 * 1024 * 1024
REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


class WriteError(ValueError):
    pass


def _is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & REPARSE_POINT)


def validate_target(path):
    """Return (Path, existing_lstat_or_None) or raise WriteError."""
    raw = str(path)
    if PureWindowsPath(raw).drive.startswith("\\\\"):
        raise WriteError("Network paths are not supported for export")
    target = Path(raw)
    if ".." in target.parts:
        raise WriteError("Path must not contain .. segments")
    if any(":" in part for part in target.parts if part != target.anchor):
        raise WriteError("Alternate data streams are not supported")
    if not target.name:
        raise WriteError("No file name")
    parent = target.parent
    try:
        parent_info = parent.stat()
    except OSError:
        raise WriteError("Folder does not exist") from None
    if not stat.S_ISDIR(parent_info.st_mode):
        raise WriteError("Folder does not exist")
    try:
        info = target.lstat()
    except FileNotFoundError:
        return target, None
    except OSError as exc:
        raise WriteError(str(exc)) from None
    if _is_link(info):
        raise WriteError("Refusing to write through a link")
    if not stat.S_ISREG(info.st_mode):
        raise WriteError("Target is not a regular file")
    if info.st_nlink != 1:
        raise WriteError("Refusing to overwrite a hard-linked file")
    return target, info


def read_existing(path, cap=MAX_PREVIEW_BYTES):
    """(bytes_or_None, size) for preview; None bytes when the file is
    absent or larger than cap (preview then shows a summary only).
    The opened file must be the same one lstat approved."""
    target, info = validate_target(path)
    if info is None:
        return None, 0
    if info.st_size > cap:
        return None, info.st_size
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    if os.name == "posix":
        flags |= os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(target, flags), "rb") as handle:
        opened = os.fstat(handle.fileno())
        if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1 \
                or not os.path.samestat(info, opened):
            raise WriteError("File changed while opening")
        data = handle.read(cap + 1)
    if len(data) != info.st_size:
        raise WriteError("File changed while reading")
    return data, info.st_size


def preview(old, new_text, old_size=None, max_lines=160, max_chars=16000):
    """Diff summary for the confirmation dialog.

    ``old`` is the existing bytes (None when absent or too large to
    diff, with old_size carrying the real size). Binary existing
    content gets a size summary, never a garbled diff."""
    new_bytes = new_text.encode("utf8")
    result = {
        "exists": old is not None or bool(old_size),
        "old_bytes": len(old) if old is not None else (old_size or 0),
        "new_bytes": len(new_bytes),
        "added": 0, "removed": 0, "diff": "", "truncated": False,
        "binary": False, "identical": False,
    }
    if old is None:
        if not old_size:
            result["added"] = len(new_text.splitlines())
        return result
    if old == new_bytes:
        result["identical"] = True
        return result
    try:
        old_text = old.decode("utf8")
    except UnicodeDecodeError:
        result["binary"] = True
        return result
    if "\x00" in old_text:
        result["binary"] = True
        return result
    lines = list(difflib.unified_diff(
        old_text.splitlines(), new_text.splitlines(),
        fromfile="current", tofile="export", lineterm=""))
    result["added"] = sum(1 for line in lines
                          if line.startswith("+")
                          and not line.startswith("+++"))
    result["removed"] = sum(1 for line in lines
                            if line.startswith("-")
                            and not line.startswith("---"))
    diff = "\n".join(lines[:max_lines])
    if len(lines) > max_lines or len(diff) > max_chars:
        result["truncated"] = True
        diff = diff[:max_chars]
    result["diff"] = diff
    return result


def _backup_name(target):
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return target.parent / (
        f"{target.name}.bak-{stamp}-{secrets.token_hex(3)}")


def _write_new_file(path, data, mode):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL \
        | getattr(os, "O_BINARY", 0)
    if os.name == "posix":
        flags |= os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags, mode), "wb") as handle:
        if os.name == "posix":
            # os.open's mode is masked by umask; set it exactly so a
            # preserved 0600 (or a new export's 0600) is really 0600.
            os.fchmod(handle.fileno(), mode)
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def snapshot(path):
    """Identity of the previewed target, to bind confirmation to it.

    Captures parent-directory identity (a swapped parent link is
    caught), target identity/size/mtime, and a content hash when the
    file is small enough to preview. write_text/restore refuse to
    proceed when the current state differs from the snapshot, so the
    user never overwrites a file they did not preview."""
    target, info = validate_target(path)
    parent_info = target.parent.lstat()
    result = {
        "parent": (parent_info.st_dev, parent_info.st_ino),
        "exists": info is not None,
        "identity": None,
        "sha256": None,
    }
    if info is not None:
        result["identity"] = (info.st_dev, info.st_ino, info.st_size,
                              info.st_mtime_ns)
        if info.st_size <= MAX_PREVIEW_BYTES:
            data, _size = read_existing(target)
            if data is not None:
                result["sha256"] = hashlib.sha256(data).hexdigest()
    return result


def _verify_snapshot(target, info, expected):
    if expected is None:
        return
    parent_info = target.parent.lstat()
    if (parent_info.st_dev, parent_info.st_ino) != expected["parent"]:
        raise WriteError("Folder changed after preview; export again")
    if expected["exists"] != (info is not None):
        raise WriteError("File changed after preview; export again")
    if info is not None:
        identity = (info.st_dev, info.st_ino, info.st_size,
                    info.st_mtime_ns)
        if identity != expected["identity"]:
            raise WriteError("File changed after preview; export again")
        if expected["sha256"] is not None:
            data, _size = read_existing(target)
            if data is None or hashlib.sha256(data).hexdigest() \
                    != expected["sha256"]:
                raise WriteError("File changed after preview; export again")


def _fsync_dir(directory):
    if os.name != "posix":
        return
    try:
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _atomic_write(target, data, info, expected=None):
    """Backup (when replacing), then temp-file + rename publish.

    Returns the backup Path or None. Any failure before the rename
    leaves the original target byte-identical; the temp file is
    always cleaned up. The target identity (and the preview snapshot,
    when given) is re-checked right before publishing so a file
    swapped in after the preview is not silently overwritten.
    Permissions: a new export is owner-only (0600); replacing a file
    preserves its existing mode instead of widening it."""
    backup = None
    if info is not None:
        current, _size = read_existing(target, cap=MAX_RESTORE_BYTES)
        if current is None:
            raise WriteError("Existing file is too large to back up")
        backup = _backup_name(target)
        _write_new_file(backup, current, 0o600)
    mode = stat.S_IMODE(info.st_mode) if info is not None else 0o600
    temp = target.parent / f".{target.name}.tmp-{secrets.token_hex(4)}"
    try:
        _write_new_file(temp, data, mode)
        _target, now = validate_target(target)
        if (info is None) != (now is None) or (
                info is not None and not os.path.samestat(info, now)):
            raise WriteError("File changed after preview; export again")
        _verify_snapshot(target, now, expected)
        os.replace(temp, target)
    finally:
        try:
            temp.unlink()
        except OSError:
            pass
    _fsync_dir(target.parent)
    return backup


def write_text(path, text, expected=None):
    """Write text to a user-chosen target with backup + atomicity.

    ``expected`` is a snapshot() taken at preview time; the write is
    refused when the target (or its folder) changed since.
    Returns {"path", "backup" (str or None), "created", "bytes"}."""
    target, info = validate_target(path)
    _verify_snapshot(target, info, expected)
    data = text.encode("utf8")
    backup = _atomic_write(target, data, info, expected)
    return {"path": str(target),
            "backup": str(backup) if backup else None,
            "created": info is None, "bytes": len(data)}


def restore(path, backup_path, expected=None, expected_backup=None):
    """Restore a backup created by write_text over its target.

    The backup must sit beside the target with the generated
    ``<name>.bak-…`` name — arbitrary files cannot be restored over
    arbitrary targets through this path. The current target (when it
    exists) is itself backed up first, so restore is reversible."""
    target, info = validate_target(path)
    backup, backup_info = validate_target(backup_path)
    if backup.parent != target.parent \
            or not backup.name.startswith(target.name + ".bak-"):
        raise WriteError("Not a backup of this file")
    if backup_info is None:
        raise WriteError("Backup no longer exists")
    _verify_snapshot(target, info, expected)
    _verify_snapshot(backup, backup_info, expected_backup)
    data, _size = read_existing(backup, cap=MAX_RESTORE_BYTES)
    if data is None:
        raise WriteError("Backup is too large to restore")
    previous = _atomic_write(target, data, info, expected)
    return {"path": str(target),
            "backup": str(previous) if previous else None,
            "created": info is None, "bytes": len(data)}
