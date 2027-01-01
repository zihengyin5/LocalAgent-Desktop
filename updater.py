"""In-app update check against GitHub Releases (notify-only).

The app never downloads or installs an update itself: builds are
unsigned, so a SHA-256 digest served by the same channel as the file
cannot authenticate the publisher.  The check only reads the latest
release metadata, and the UI offers to open the official release page
so the user can download manually and verify the published checksum.
In-app download/install may only return once Authenticode publisher
verification of the downloaded build is implemented (see
docs/signing.md); the checksum would then be a second check, not the
only one.

Nothing here runs on its own: the UI starts a background check after
launch (throttled, skippable per version) and offers a manual check
button.  The check contacts api.github.com (falling back to github.com)
and sends no credentials, profile data or identifiers beyond the
User-Agent below.
"""
import re
import time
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
    page_url: str         # official release page, for manual download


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
    # Assets are deliberately ignored: the app does not download or
    # install updates (unsigned builds; see module docstring), so no
    # asset name, URL, size or digest is parsed or exposed to the UI.
    return Release(
        version=".".join(map(str, version)),
        tag=tag,
        name=name[:200] if isinstance(name, str) else tag,
        notes=notes[:4000] if isinstance(notes, str) else "",
        page_url=page_url,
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
