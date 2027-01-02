"""In-app update check, download and install against GitHub Releases.

Only the exact ``LocalAgent-Windows-x64.zip`` asset of this
repository's latest stable release is accepted, only over HTTPS from
GitHub's own hosts, and only when GitHub publishes a SHA-256 digest
that the downloaded bytes match.  The archive is extracted with
path/size/symlink guards into a staging folder beside the install,
and -- after the user confirms -- a small script waits for this
process to exit, renames the old install folder to a kept backup,
renames the staged folder into its place and relaunches, rolling
back if any step fails.

Honesty note: builds are unsigned, so a digest served by the same
channel as the file proves integrity, not publisher identity.  That
is why installing always needs the user's explicit confirmation and
the official release page remains one click away.

Nothing here runs on its own: the UI starts a background check after
launch (throttled, skippable per version) and offers a manual check
button.  The check contacts api.github.com (falling back to github.com)
and sends no credentials, profile data or identifiers beyond the
User-Agent below.
"""
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

from storage import JsonFile
from version import __version__

REPO = "zihengyin5/LocalAgent-Desktop"
API_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_URL = f"https://github.com/{REPO}/releases/latest"
USER_AGENT = f"LocalAgentDesktop/{__version__} (+https://github.com/{REPO})"
MAX_API_BYTES = 1024 * 1024
MAX_ASSET_BYTES = 300 * 1024 * 1024
MAX_EXTRACTED_BYTES = 1024 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 10000
ASSET_NAME = "LocalAgent-Windows-x64.zip"
# GitHub redirects asset downloads to signed URLs on these hosts only.
_DOWNLOAD_HOSTS = {"github.com", "objects.githubusercontent.com",
                   "release-assets.githubusercontent.com"}
CHECK_INTERVAL = 12 * 3600  # automatic checks at most twice a day


class UpdateError(ValueError):
    pass


def parse_version(text):
    """'v1.2.3' / '1.2.3' -> (1, 2, 3); anything else -> None."""
    if not isinstance(text, str) or len(text) > 32:
        return None
    # Bounded digits: int() of a hostile thousand-digit tag raises.
    match = re.fullmatch(r"v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})", text.strip())
    if not match:
        return None
    return tuple(int(part) for part in match.groups())


def is_newer(candidate, current=__version__):
    new, old = parse_version(candidate), parse_version(current)
    return bool(new and old and new > old)


@dataclass(frozen=True)
class Release:
    version: str          # "0.5.1" (no leading v)
    tag: str              # "v0.5.1"
    name: str
    notes: str
    page_url: str         # official release page
    asset_name: str = ""  # ASSET_NAME when the release carries it
    asset_url: str = ""
    asset_size: int = 0
    sha256: str = ""      # "" when GitHub published no digest


@dataclass(frozen=True)
class PreparedUpdate:
    """A downloaded, digest-verified, safely extracted update."""
    version: str
    zip_path: Path        # verified archive (kept until install)
    staged_dir: Path      # extracted LocalAgent/ folder, ready to rename
    sha256: str


def _release_page_url(url, tag=""):
    """Only this repository's own release page for the exact tag.

    The page URL is the one thing the UI opens for the user, so a
    hostile or spoofed metadata payload must not be able to point it
    at another repository, a look-alike host, or a different release.
    """
    if (not isinstance(url, str) or len(url) > 2048 or "\\" in url
            or "#" in url or any(ord(c) <= 0x20 or ord(c) == 0x7f for c in url)):
        return False
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.hostname != "github.com"
            or "@" in parts.netloc):
        return False
    # No dot-segment or encoded-dot escape out of the releases prefix.
    segments = parts.path.lower().split("/")
    if any(seg in (".", "..") or "%2e" in seg for seg in segments):
        return False
    if parts.query:
        return False
    prefix = f"/{REPO}/releases/tag/"
    if tag:
        return parts.path == prefix + tag
    return parts.path.startswith(prefix)


def _release_asset_url(url, tag):
    """Only this repository's exact update asset for the exact tag."""
    if (not isinstance(url, str) or len(url) > 2048 or "\\" in url
            or "#" in url or "?" in url
            or any(ord(c) <= 0x20 or ord(c) == 0x7f for c in url)):
        return False
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.hostname == "github.com"
            and "@" not in parts.netloc
            and parts.path == f"/{REPO}/releases/download/{tag}/{ASSET_NAME}")


def _default_get(url, **kwargs):
    """GET with no environment influence.

    The module-level requests helper trusts the environment:
    HTTPS_PROXY (possibly with credentials), REQUESTS_CA_BUNDLE and
    ~/.netrc basic auth would all be carried to GitHub.  Update
    checks need none of that, so use a
    trust_env=False session, matching the Ollama and installer
    clients.  The session lives until the caller closes the
    (streamed) response.
    """
    session = requests.Session()
    session.trust_env = False
    try:
        response = session.get(url, **kwargs)
    except BaseException:
        session.close()
        raise
    close = response.close

    def _close():
        try:
            close()
        finally:
            session.close()

    response.close = _close
    return response


def _get_following(get, url, hosts, **kwargs):
    """GET with manual redirects: https + host allowlist on every hop.

    requests' default redirect handling would happily follow a hop to
    http:// or an internal address, turning the check into a blind
    GET against the user's network.
    """
    for _ in range(6):
        response = get(url, allow_redirects=False, **kwargs)
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        location = (getattr(response, "headers", None) or {}).get("Location", "")
        response.close()
        target = urljoin(url, location)
        parts = urlsplit(target)
        if (parts.scheme != "https" or parts.hostname not in hosts
                or "@" in parts.netloc or "\\" in target
                or any(ord(c) <= 0x20 or ord(c) == 0x7f for c in target)):
            raise UpdateError("Refused update redirect")
        url = target
    raise UpdateError("Too many update redirects")


def parse_release(payload):
    if not isinstance(payload, dict):
        raise UpdateError("Unexpected update response")
    if payload.get("draft") or payload.get("prerelease"):
        raise UpdateError("Latest release is not a stable release")
    tag = payload.get("tag_name")
    version = parse_version(tag)
    if version is None:
        raise UpdateError("Latest release has no version tag")
    tag = tag.strip()
    page_url = payload.get("html_url") or ""
    if not _release_page_url(page_url, tag):
        page_url = RELEASES_URL
    name = payload.get("name")
    notes = payload.get("body")
    asset_name = asset_url = sha256 = ""
    asset_size = 0
    assets = payload.get("assets")
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            filename = asset.get("name")
            url = asset.get("browser_download_url")
            size = asset.get("size")
            if (filename == ASSET_NAME and _release_asset_url(url, tag)
                    and type(size) is int and 0 < size <= MAX_ASSET_BYTES):
                asset_name, asset_url, asset_size = filename, url, size
                digest = asset.get("digest")
                if isinstance(digest, str):
                    match = re.fullmatch(r"sha256:([0-9a-fA-F]{64})",
                                         digest.strip())
                    if match:
                        sha256 = match.group(1).lower()
                break
    return Release(
        version=".".join(map(str, version)),
        tag=tag,
        name=name[:200] if isinstance(name, str) else tag,
        notes=notes[:4000] if isinstance(notes, str) else "",
        page_url=page_url,
        asset_name=asset_name,
        asset_url=asset_url,
        asset_size=asset_size,
        sha256=sha256,
    )


def fetch_latest(get=None):
    """GET the latest-release metadata (bounded, no credentials)."""
    get = get or _default_get
    response = _get_following(get, API_URL, {"api.github.com"},
                              timeout=10, stream=True, headers={
                                  "Accept": "application/vnd.github+json",
                                  "User-Agent": USER_AGENT,
                              })
    try:
        if response.status_code in (403, 429):
            # Unauthenticated API quota is per-IP and can be exhausted on
            # shared networks; the web redirect still reveals the tag.
            return _fetch_latest_tag(get)
        if response.status_code != 200:
            raise UpdateError(f"GitHub returned HTTP {response.status_code}")
        raw = b""
        for chunk in response.iter_content(65536):
            raw += chunk
            if len(raw) > MAX_API_BYTES:
                raise UpdateError("Update response too large")
    finally:
        response.close()
    import json
    try:
        payload = json.loads(raw.decode("utf8"))
    except (UnicodeDecodeError, ValueError):
        raise UpdateError("Unreadable update response") from None
    return parse_release(payload)


def _fetch_latest_tag(get):
    response = get(RELEASES_URL, timeout=10, allow_redirects=False,
                   headers={"User-Agent": USER_AGENT})
    try:
        location = response.headers.get("Location", "")
    finally:
        response.close()
    match = re.fullmatch(
        rf"https://github\.com/{re.escape(REPO)}/releases/tag/(v\d+\.\d+\.\d+)",
        location.strip())
    if not match:
        raise UpdateError("Could not read the latest release tag")
    tag = match.group(1)
    return Release(version=tag[1:], tag=tag, name=tag, notes="",
                   page_url=location.strip())

def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(262144), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download_zip(release, folder, progress=None, cancel=None, get=None):
    target = folder / ASSET_NAME
    partial = folder / (ASSET_NAME + ".part")
    get = get or _default_get
    response = _get_following(get, release.asset_url, _DOWNLOAD_HOSTS,
                              timeout=30, stream=True,
                              headers={"User-Agent": USER_AGENT})
    digest = hashlib.sha256()
    done = 0
    try:
        if response.status_code != 200:
            raise UpdateError(f"Download failed: HTTP {response.status_code}")
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                     | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as handle:
            for chunk in response.iter_content(262144):
                if cancel is not None and cancel.is_set():
                    raise UpdateError("cancelled")
                if not chunk:
                    continue
                done += len(chunk)
                if done > MAX_ASSET_BYTES:
                    raise UpdateError("Download too large")
                digest.update(chunk)
                handle.write(chunk)
                if progress and release.asset_size:
                    progress(min(100, round(100 * done / release.asset_size)))
            handle.flush()
            os.fsync(handle.fileno())
    finally:
        response.close()
    if digest.hexdigest() != release.sha256:
        partial.unlink(missing_ok=True)
        raise UpdateError("SHA-256 mismatch; download discarded")
    partial.replace(target)
    return target


def _extract_staged(zip_path, folder):
    """Extract LocalAgent/ with zip-slip, symlink and size guards."""
    staged_root = folder / "staged"
    staged_root.mkdir()
    total = 0
    seen = set()
    with zipfile.ZipFile(zip_path) as archive:
        infos = archive.infolist()
        if not infos or len(infos) > MAX_ARCHIVE_ENTRIES:
            raise UpdateError("Update archive has too many entries")
        for info in infos:
            name = info.filename
            if (not name.startswith("LocalAgent/") or "\\" in name
                    or name.startswith("/") or ":" in name.split("/")[0]):
                raise UpdateError("Update archive has an unsafe path")
            parts = [part for part in name.split("/") if part]
            if any(part in (".", "..") for part in parts):
                raise UpdateError("Update archive has an unsafe path")
            mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise UpdateError("Update archive contains a link")
            if name.endswith("/"):
                continue
            if name in seen:
                raise UpdateError("Update archive has duplicate entries")
            seen.add(name)
            total += info.file_size
            if total > MAX_EXTRACTED_BYTES:
                raise UpdateError("Update archive extracts too large")
            destination = staged_root.joinpath(*parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, open(destination, "wb") as out:
                shutil.copyfileobj(source, out, 262144)
    staged = staged_root / "LocalAgent"
    if not (staged / "LocalAgent.exe").is_file():
        raise UpdateError("Update archive has no LocalAgent.exe")
    if not (staged / "_internal").is_dir():
        raise UpdateError("Update archive is not an onedir bundle")
    return staged


def prepare_update(release, install_dir, progress=None, cancel=None,
                   get=None):
    """Download, verify and stage the update beside the install.

    Staging lives in the install folder's parent so the final swap is
    a same-volume rename.  Any failure removes the staging folder.
    """
    if not release.asset_url or not _release_asset_url(
            release.asset_url, release.tag):
        raise UpdateError("This release has no Windows download")
    if not release.sha256:
        raise UpdateError("This release publishes no SHA-256 digest")
    if parse_version(release.version) is None:
        raise UpdateError("Invalid release version")
    install_dir = Path(install_dir)
    parent = install_dir.parent
    if not parent.is_dir() or parent.is_symlink():
        raise UpdateError("Invalid install folder")
    folder = Path(tempfile.mkdtemp(prefix=".LocalAgent-update-",
                                   dir=parent))
    try:
        zip_path = _download_zip(release, folder, progress, cancel, get)
        staged = _extract_staged(zip_path, folder)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return PreparedUpdate(release.version, zip_path, staged, release.sha256)


def discard_prepared(prepared):
    """Remove a staged update the user decided not to install."""
    if prepared is not None:
        shutil.rmtree(prepared.zip_path.parent, ignore_errors=True)


def _install_path(path):
    text = str(path)
    if any(c in text for c in '"\r\n\0'):
        raise UpdateError("Unsafe install path")
    return text


def install_and_restart(prepared, target_exe=None, pid=None, spawn=None):
    """Swap the staged folder into place after this process exits.

    The old install folder is renamed to a timestamped backup and
    kept; if the swap or relaunch fails the backup is renamed back.
    Paths travel in environment variables, never inside the batch
    file (cmd.exe parses .bat in the legacy OEM codepage, which
    corrupts Chinese/Japanese/space paths); the script stays ASCII.
    """
    if sys.platform != "win32" and spawn is None:
        raise UpdateError("Automatic install is Windows-only")
    target_exe = Path(target_exe) if target_exe else Path(sys.executable)
    pid = os.getpid() if pid is None else pid
    if type(pid) is not int or not 0 < pid < 2**31:
        raise UpdateError("Invalid process id")
    if target_exe.name.lower() != "localagent.exe":
        raise UpdateError("Invalid install target")
    target_dir = target_exe.parent
    staged = Path(prepared.staged_dir)
    if not (staged / "LocalAgent.exe").is_file():
        raise UpdateError("Staged update is missing")
    if staged.parent.parent.parent.resolve() != target_dir.parent.resolve():
        raise UpdateError("Staged update is not beside the install")
    if not re.fullmatch(r"[0-9a-f]{64}", prepared.sha256 or ""):
        raise UpdateError("Update digest is missing; refusing to install")
    if _file_sha256(prepared.zip_path) != prepared.sha256:
        raise UpdateError("Update file changed after download; discarded")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = target_dir.with_name(
        f"{target_dir.name}.bak-{stamp}-{pid}")
    if backup.exists():
        raise UpdateError("Backup folder already exists")
    script = prepared.zip_path.parent / "install-update.bat"
    script.write_text(
        "@echo off\r\n"
        "setlocal\r\n"
        "set /a TRIES=0\r\n"
        ":wait\r\n"
        f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul\r\n'
        "if errorlevel 1 goto install\r\n"
        "set /a TRIES+=1\r\n"
        "if %TRIES% GEQ 120 goto install\r\n"
        "ping -n 2 127.0.0.1 >nul\r\n"
        "goto wait\r\n"
        ":install\r\n"
        '"%SystemRoot%\\System32\\certutil.exe" -hashfile '
        '"%LOCALAGENT_UPDATE_ZIP%" SHA256 | '
        'findstr /I /C:"%LOCALAGENT_UPDATE_SHA%" >nul\r\n'
        "if errorlevel 1 goto abort\r\n"
        'move "%LOCALAGENT_UPDATE_DST%" "%LOCALAGENT_UPDATE_BAK%" >nul 2>&1\r\n'
        "if errorlevel 1 goto abort\r\n"
        'move "%LOCALAGENT_UPDATE_SRC%" "%LOCALAGENT_UPDATE_DST%" >nul 2>&1\r\n'
        "if errorlevel 1 goto rollback\r\n"
        'if not exist "%LOCALAGENT_UPDATE_DST%\\LocalAgent.exe" goto rollback\r\n'
        'start "" "%LOCALAGENT_UPDATE_DST%\\LocalAgent.exe"\r\n'
        "goto cleanup\r\n"
        ":rollback\r\n"
        'if exist "%LOCALAGENT_UPDATE_DST%" move "%LOCALAGENT_UPDATE_DST%" '
        '"%LOCALAGENT_UPDATE_SRC%" >nul 2>&1\r\n'
        'move "%LOCALAGENT_UPDATE_BAK%" "%LOCALAGENT_UPDATE_DST%" >nul 2>&1\r\n'
        'if exist "%LOCALAGENT_UPDATE_DST%\\LocalAgent.exe" '
        'start "" "%LOCALAGENT_UPDATE_DST%\\LocalAgent.exe"\r\n'
        "goto done\r\n"
        ":abort\r\n"
        'if exist "%LOCALAGENT_UPDATE_DST%\\LocalAgent.exe" '
        'start "" "%LOCALAGENT_UPDATE_DST%\\LocalAgent.exe"\r\n'
        "goto done\r\n"
        ":cleanup\r\n"
        'del "%LOCALAGENT_UPDATE_ZIP%" >nul 2>&1\r\n'
        ":done\r\n"
        'del "%~f0"\r\n',
        encoding="ascii", errors="strict",
    )
    env = dict(os.environ)
    env["LOCALAGENT_UPDATE_SRC"] = _install_path(staged)
    env["LOCALAGENT_UPDATE_DST"] = _install_path(target_dir)
    env["LOCALAGENT_UPDATE_BAK"] = _install_path(backup)
    env["LOCALAGENT_UPDATE_ZIP"] = _install_path(prepared.zip_path)
    env["LOCALAGENT_UPDATE_SHA"] = prepared.sha256
    cmd = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                       "System32", "cmd.exe")
    spawn = spawn or subprocess.Popen
    spawn([cmd, "/c", str(script)], env=env,
          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
          | getattr(subprocess, "DETACHED_PROCESS", 0),
          close_fds=True)
    return script


def _valid_state(data):
    last = data.get("last_check", 0) if isinstance(data, dict) else None
    skipped = data.get("skipped", "") if isinstance(data, dict) else None
    return (isinstance(data, dict)
            and type(last) in (int, float) and 0 <= last < 2**41
            and isinstance(skipped, str) and len(skipped) <= 32
            and (not skipped or parse_version(skipped) is not None))


class UpdateState:
    """Throttle automatic checks and remember a skipped version."""

    def __init__(self, directory):
        self.file = JsonFile(Path(directory) / "update.json",
                             {"last_check": 0, "skipped": ""}, _valid_state)

    def due(self, now=None):
        now = time.time() if now is None else now
        last = float(self.file.data.get("last_check", 0))
        # A future timestamp (clock moved backwards) must not suppress
        # update checks until that date arrives again.
        return last > now or now - last >= CHECK_INTERVAL

    def skipped(self, version):
        return self.file.data.get("skipped") == version

    def record(self, now=None, skipped=None):
        data = dict(self.file.data)
        data["last_check"] = time.time() if now is None else now
        if skipped is not None:
            data["skipped"] = skipped
        try:
            self.file.commit(data)
        except (OSError, ValueError):
            pass  # a broken state file must never block the app
