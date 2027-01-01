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
    if not isinstance(text, str):
        return None
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text.strip())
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


def _release_url(url, kind):
    """Only this repository's own release pages / asset downloads."""
    if not isinstance(url, str) or len(url) > 2048:
        return False
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != "github.com":
        return False
    prefix = f"/{REPO}/releases/"
    if kind == "page":
        return parts.path.startswith(prefix + "tag/")
    return parts.path.startswith(prefix + "download/")


def parse_release(payload):
    if not isinstance(payload, dict):
        raise UpdateError("Unexpected update response")
    if payload.get("draft") or payload.get("prerelease"):
        raise UpdateError("Latest release is not a stable release")
    tag = payload.get("tag_name")
    version = parse_version(tag)
    if version is None:
        raise UpdateError("Latest release has no version tag")
    page_url = payload.get("html_url") or ""
    if not _release_url(page_url, "page"):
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
                    and _release_url(url, "download")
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
    get = get or requests.get
    response = get(API_URL, timeout=10, stream=True, headers={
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
    if not release.asset_url:
        raise UpdateError("This release has no Windows download")
    if not release.sha256:
        raise UpdateError("This release publishes no SHA-256 digest")
    folder = Path(folder) if folder else Path(tempfile.gettempdir()) / "LocalAgent-update"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"LocalAgent-{release.version}.exe"
    partial = target.with_suffix(".part")
    get = get or requests.get
    response = get(release.asset_url, timeout=30, stream=True,
                   headers={"User-Agent": USER_AGENT})
    digest = hashlib.sha256()
    done = 0
    try:
        if response.status_code != 200:
            raise UpdateError(f"Download failed: HTTP {response.status_code}")
        with open(partial, "wb") as handle:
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
    finally:
        response.close()
    if digest.hexdigest() != release.sha256:
        partial.unlink(missing_ok=True)
        raise UpdateError("SHA-256 mismatch; download discarded")
    partial.replace(target)
    return target


def _batch_path(path):
    text = str(path)
    if any(c in text for c in '"\r\n'):
        raise UpdateError("Unsafe install path")
    return text.replace("%", "%%")


def install_and_restart(downloaded, target=None, pid=None, spawn=None):
    """Replace the running exe after this process exits, then relaunch.

    Windows + frozen build only; the caller confirms with the user first
    and then quits the app.  If the copy fails (e.g. protected folder)
    the downloaded build is launched directly so the user still gets the
    new version, and the old shortcut simply stays on the old build.
    """
    if sys.platform != "win32" and spawn is None:
        raise UpdateError("Automatic install is Windows-only")
    downloaded = Path(downloaded)
    target = Path(target) if target else Path(sys.executable)
    pid = pid or os.getpid()
    if not downloaded.is_file():
        raise UpdateError("Downloaded update is missing")
    script = downloaded.parent / "install-update.bat"
    script.write_text(
        "@echo off\r\n"
        "setlocal\r\n"
        f'set "SRC={_batch_path(downloaded)}"\r\n'
        f'set "DST={_batch_path(target)}"\r\n'
        "set /a TRIES=0\r\n"
        ":wait\r\n"
        f'tasklist /FI "PID eq {int(pid)}" 2>nul | find "{int(pid)}" >nul\r\n'
        "if errorlevel 1 goto install\r\n"
        "set /a TRIES+=1\r\n"
        "if %TRIES% GEQ 120 goto install\r\n"
        "ping -n 2 127.0.0.1 >nul\r\n"
        "goto wait\r\n"
        ":install\r\n"
        'copy /Y "%SRC%" "%DST%" >nul 2>&1\r\n'
        "if errorlevel 1 (\r\n"
        '  start "" "%SRC%"\r\n'
        ") else (\r\n"
        '  start "" "%DST%"\r\n'
        ")\r\n"
        'del "%~f0"\r\n',
        encoding="ascii", errors="strict",
    )
    spawn = spawn or subprocess.Popen
    spawn(["cmd.exe", "/c", str(script)],
          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
          | getattr(subprocess, "DETACHED_PROCESS", 0),
          close_fds=True)
    return script


def _valid_state(data):
    return (isinstance(data, dict)
            and isinstance(data.get("last_check", 0), (int, float))
            and isinstance(data.get("skipped", ""), str))


class UpdateState:
    """Throttle automatic checks and remember a skipped version."""

    def __init__(self, directory):
        self.file = JsonFile(Path(directory) / "update.json",
                             {"last_check": 0, "skipped": ""}, _valid_state)

    def due(self, now=None):
        now = time.time() if now is None else now
        return now - float(self.file.data.get("last_check", 0)) >= CHECK_INTERVAL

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
