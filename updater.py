"""In-app update check against GitHub Releases.

The check is read-only until the user explicitly confirms an install.
Downloads are accepted only from this repository's release assets, are
size-capped, and must match the SHA-256 digest GitHub publishes for the
asset before anything is replaced.  Nothing here runs on its own: the UI
starts a background check after launch (throttled, skippable per version)
and offers a manual check button.
"""
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import requests

from storage import JsonFile
from version import __version__

REPO = "zihengyin5/LocalAgent-Desktop"
API_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_URL = f"https://github.com/{REPO}/releases/latest"
USER_AGENT = f"LocalAgentDesktop/{__version__} (+https://github.com/{REPO})"
MAX_ASSET_BYTES = 300 * 1024 * 1024
MAX_API_BYTES = 1024 * 1024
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
    page_url: str
    asset_name: str       # "" when the release has no Windows exe asset
    asset_url: str
    asset_size: int
    sha256: str           # "" when GitHub published no digest


def _release_url(url, kind, tag=""):
    """Only this repository's own release pages / asset downloads.

    When tag is given the URL must belong to that exact release:
    a v9.9.9 payload carrying an old release's asset (with its
    matching digest) must not pass as the new version."""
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
    prefix = f"/{REPO}/releases/"
    if kind == "page":
        if tag:
            return parts.path == prefix + "tag/" + tag
        return parts.path.startswith(prefix + "tag/")
    if tag:
        asset_prefix = prefix + "download/" + tag + "/"
        return (parts.path.startswith(asset_prefix)
                and "/" not in parts.path[len(asset_prefix):]
                and len(parts.path) > len(asset_prefix))
    return parts.path.startswith(prefix + "download/")


# GitHub redirects asset downloads to signed URLs on these hosts only.
_DOWNLOAD_HOSTS = {"github.com", "objects.githubusercontent.com",
                   "release-assets.githubusercontent.com"}


def _default_get(url, **kwargs):
    """GET with no environment influence.

    The module-level requests helper trusts the environment:
    HTTPS_PROXY (possibly with credentials), REQUESTS_CA_BUNDLE and
    ~/.netrc basic auth would all be carried to GitHub and to the
    redirect CDN hosts.  Update checks need none of that, so use a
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
    http:// or an internal address; the SHA-256 check protects the
    installed file, but not the user's network from a blind GET.
    """
    from urllib.parse import urljoin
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
    if not _release_url(page_url, "page", tag):
        page_url = RELEASES_URL
    name = payload.get("name")
    notes = payload.get("body")
    asset_name = asset_url = sha256 = ""
    asset_size = 0
    assets = payload.get("assets")
    if isinstance(assets, list):
        candidates = []
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            filename = asset.get("name")
            url = asset.get("browser_download_url")
            size = asset.get("size")
            if (isinstance(filename, str) and filename.lower().endswith(".exe")
                    and _release_url(url, "download", tag)
                    and isinstance(size, int) and 0 < size <= MAX_ASSET_BYTES):
                candidates.append(asset)
        # Prefer the exact published name; otherwise a single exe asset.
        chosen = next((a for a in candidates if a["name"] == "LocalAgent.exe"),
                      candidates[0] if len(candidates) == 1 else None)
        if chosen is not None:
            asset_name = chosen["name"]
            asset_url = chosen["browser_download_url"]
            asset_size = chosen["size"]
            digest = chosen.get("digest")
            if isinstance(digest, str):
                match = re.fullmatch(r"sha256:([0-9a-fA-F]{64})", digest.strip())
                if match:
                    sha256 = match.group(1).lower()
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
                   page_url=location.strip(), asset_name="", asset_url="",
                   asset_size=0, sha256="")


def download(release, folder=None, progress=None, cancel=None, get=None):
    """Download the exe asset and verify its SHA-256. Returns the Path.

    Refuses to hand back an unverified file: without a published digest
    the caller should send the user to the release page instead.
    """
    if not release.asset_url or not _release_url(
            release.asset_url, "download", release.tag):
        raise UpdateError("This release has no Windows download")
    if not release.sha256:
        raise UpdateError("This release publishes no SHA-256 digest")
    if parse_version(release.version) is None:
        raise UpdateError("Invalid release version")
    if folder:
        folder = Path(folder)
        if folder.is_symlink():
            raise UpdateError("Unsafe download folder")
        folder.mkdir(parents=True, exist_ok=True)
    else:
        # Unpredictable per-download directory: a fixed temp path could
        # be pre-planted (symlink/junction or a swapped exe between the
        # verified download and the install step).
        folder = Path(tempfile.mkdtemp(prefix="LocalAgent-update-"))
    target = folder / f"LocalAgent-{release.version}.exe"
    partial = target.with_suffix(".part")
    get = get or _default_get
    response = _get_following(get, release.asset_url, _DOWNLOAD_HOSTS,
                              timeout=30, stream=True,
                              headers={"User-Agent": USER_AGENT})
    digest = hashlib.sha256()
    done = 0
    try:
        if response.status_code != 200:
            raise UpdateError(f"Download failed: HTTP {response.status_code}")
        # Never write through a pre-planted link at the partial path.
        partial.unlink(missing_ok=True)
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
    except BaseException:
        # Cancelled / oversized / failed downloads leave nothing behind
        # that a later step could mistake for a verified update.
        partial.unlink(missing_ok=True)
        raise
    finally:
        response.close()
    if digest.hexdigest() != release.sha256:
        partial.unlink(missing_ok=True)
        raise UpdateError("SHA-256 mismatch; download discarded")
    partial.replace(target)
    return target


def _install_path(path):
    text = str(path)
    if any(c in text for c in '"\r\n\0'):
        raise UpdateError("Unsafe install path")
    return text


def _file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(262144), b""):
            digest.update(chunk)
    return digest.hexdigest()


def install_and_restart(downloaded, target=None, pid=None, spawn=None,
                        sha256=""):
    """Replace the running exe after this process exits, then relaunch.

    Windows + frozen build only; the caller confirms with the user first
    and then quits the app.

    Paths travel in environment variables, never inside the batch file:
    cmd.exe parses .bat files in the legacy OEM codepage, so a literal
    Chinese/Japanese/space path (e.g. under OneDrive - 学校法人…)
    would corrupt or fail to encode.  The script itself stays pure
    ASCII; CreateProcess passes the environment as Unicode.

    Rollback: the old exe is copied to "<exe>.bak" first and kept after
    a successful update.  If the copy fails or the size differs, the
    backup is restored and relaunched; if even that is impossible the
    downloaded build is launched directly so the user still gets the
    new version, and the old shortcut simply stays on the old build.
    """
    if sys.platform != "win32" and spawn is None:
        raise UpdateError("Automatic install is Windows-only")
    downloaded = Path(downloaded)
    target = Path(target) if target else Path(sys.executable)
    pid = os.getpid() if pid is None else pid
    if type(pid) is not int or not 0 < pid < 2**31:
        raise UpdateError("Invalid process id")
    if not downloaded.is_file() or downloaded.suffix.lower() != ".exe":
        raise UpdateError("Downloaded update is missing")
    # The download was verified when it landed, but time passes
    # before install (user confirmation, restart). Re-verify the
    # actual bytes now, and again inside the install script right
    # before copying/launching, so a swapped file is never executed.
    if not re.fullmatch(r"[0-9a-f]{64}", sha256 or ""):
        raise UpdateError("Update digest is missing; refusing to install")
    if _file_sha256(downloaded) != sha256:
        raise UpdateError("Update file changed after download; discarded")
    if target.suffix.lower() != ".exe" or not target.parent.is_dir():
        raise UpdateError("Invalid install target")
    try:
        if downloaded.resolve() == target.resolve():
            raise UpdateError("Update source is the install target")
    except OSError:
        pass
    src = _install_path(downloaded)
    dst = _install_path(target)
    backup = dst + ".bak"
    script = downloaded.parent / "install-update.bat"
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
        # Re-verify the downloaded bytes at install time: the file
        # was checked at download, but a local process could have
        # swapped it since. Never copy or launch an unverified file.
        '"%SystemRoot%\\System32\\certutil.exe" -hashfile '
        '"%LOCALAGENT_UPDATE_SRC%" SHA256 | '
        'findstr /I /C:"%LOCALAGENT_UPDATE_SHA%" >nul\r\n'
        "if errorlevel 1 goto abort\r\n"
        'if not exist "%LOCALAGENT_UPDATE_DST%" goto copy_new\r\n'
        'copy /Y "%LOCALAGENT_UPDATE_DST%" "%LOCALAGENT_UPDATE_BAK%" >nul 2>&1\r\n'
        # No backup, no overwrite: run the new build from its download
        # location instead of risking a half-copied install.
        "if errorlevel 1 goto launch_src\r\n"
        ":copy_new\r\n"
        'copy /Y "%LOCALAGENT_UPDATE_SRC%" "%LOCALAGENT_UPDATE_DST%" >nul 2>&1\r\n'
        "if errorlevel 1 goto rollback\r\n"
        'for %%F in ("%LOCALAGENT_UPDATE_SRC%") do set "SRC_SIZE=%%~zF"\r\n'
        'for %%F in ("%LOCALAGENT_UPDATE_DST%") do set "DST_SIZE=%%~zF"\r\n'
        'if not "%SRC_SIZE%"=="%DST_SIZE%" goto rollback\r\n'
        '"%SystemRoot%\\System32\\certutil.exe" -hashfile '
        '"%LOCALAGENT_UPDATE_DST%" SHA256 | '
        'findstr /I /C:"%LOCALAGENT_UPDATE_SHA%" >nul\r\n'
        "if errorlevel 1 goto rollback\r\n"
        'start "" "%LOCALAGENT_UPDATE_DST%"\r\n'
        "goto done\r\n"
        ":abort\r\n"
        # Digest mismatch: keep running the old build, launch nothing
        # from the download folder.
        'if exist "%LOCALAGENT_UPDATE_DST%" start "" '
        '"%LOCALAGENT_UPDATE_DST%"\r\n'
        "goto done\r\n"
        ":rollback\r\n"
        'if not exist "%LOCALAGENT_UPDATE_BAK%" goto launch_src\r\n'
        'copy /Y "%LOCALAGENT_UPDATE_BAK%" "%LOCALAGENT_UPDATE_DST%" >nul 2>&1\r\n'
        "if errorlevel 1 goto launch_src\r\n"
        'start "" "%LOCALAGENT_UPDATE_DST%"\r\n'
        "goto done\r\n"
        ":launch_src\r\n"
        'start "" "%LOCALAGENT_UPDATE_SRC%"\r\n'
        ":done\r\n"
        'del "%~f0"\r\n',
        encoding="ascii", errors="strict",
    )
    env = dict(os.environ)
    env["LOCALAGENT_UPDATE_SRC"] = src
    env["LOCALAGENT_UPDATE_DST"] = dst
    env["LOCALAGENT_UPDATE_BAK"] = backup
    env["LOCALAGENT_UPDATE_SHA"] = sha256
    # Absolute cmd.exe: never resolve it through a hijackable PATH/cwd.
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
