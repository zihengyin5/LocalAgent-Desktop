"""First-run integrated setup: Ollama engine + default model.

LocalAgent Desktop is a client; Ollama is the inference engine.  Instead of
bundling a llama.cpp build (per-GPU binaries, GGUF management, a second
update channel), first launch provisions the official Ollama:

1. Probe the local service and check installed models.
2. If Ollama is installed but not running, verify its signature on Windows
   and start ``ollama serve``.
3. On Windows, if it is missing, download the official installer from
   ollama.com, verify its Authenticode signature is valid and issued to
   Ollama Inc., then install silently (per-user, no admin rights).
4. If no local chat model is installed, pull the default model.

Setup reports ``(stage, percent)`` progress where
percent is -1 for indeterminate stages. Provisioning requires the
user's confirmation. Cancellation is cooperative between blocking operations.
"""

from contextlib import contextmanager
import ctypes
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse

import requests

import core
from storage import JsonFile, quarantine, regular_file_info

DEFAULT_MODEL = "qwen2.5:7b"
# Hardware probe failed: RAM is unknown, so fall back to a model a
# modest machine can actually run instead of assuming 7b fits.
FALLBACK_MODEL = "qwen2.5:3b"


def default_model(stats=None):
    """First-run model sized to this machine, not always 7b.

    A 4 GiB laptop pulling qwen2.5:7b gets a model it cannot run;
    a 32 GiB machine can do better.  core.recommend already maps
    the RAM+VRAM budget to a qwen2.5 tag with tool support."""
    try:
        return core.recommend(
            core.hardware(False) if stats is None else stats)
    except Exception:
        return FALLBACK_MODEL


def model_download_bytes(model):
    """Approximate on-disk size from the catalog; 0 when unknown."""
    for tag, size_gib, *_rest in core.MODEL_CATALOG:
        if tag == model:
            return int(size_gib * 1024**3)
    return 0


def model_size_label(model):
    """Approximate download size for the confirmation prompt."""
    size = model_download_bytes(model)
    return f"{size / 1024**3:.1f}" if size else "?"


def check_disk_space(model, path=None, free_bytes=None):
    """Refuse a multi-GB pull the disk cannot hold, up front.

    Needs the download plus headroom for Ollama's blob store
    bookkeeping; unknown-size models skip the check rather than
    blocking on a guess.  Returns the free bytes observed."""
    needed = model_download_bytes(model)
    if not needed:
        return None
    needed = int(needed * 1.2) + 512 * 1024**2
    if free_bytes is None:
        target = pathlib.Path(
            path or os.environ.get("OLLAMA_MODELS")
            or pathlib.Path.home() / ".ollama" / "models")
        while not target.exists() and target.parent != target:
            target = target.parent
        free_bytes = shutil.disk_usage(target).free
    if free_bytes < needed:
        raise BootstrapError(
            f"Not enough disk space for {model}: needs about "
            f"{needed / 1024**3:.1f} GiB free, "
            f"{free_bytes / 1024**3:.1f} GiB available")
    return free_bytes
INSTALLER_URL = "https://ollama.com/download/OllamaSetup.exe"
# ollama.com redirects the installer to Ollama's GitHub release assets.
ALLOWED_INSTALLER_HOSTS = {
    "ollama.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}
SILENT_INSTALL_ARGS = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"]


class BootstrapError(RuntimeError):
    pass


class BootstrapCancelled(Exception):
    pass


def _check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise BootstrapCancelled


def find_ollama(env=None, which=None, platform=None):
    """Locate an installed ollama executable, or return None."""
    env = os.environ if env is None else env
    which = shutil.which if which is None else which
    platform = sys.platform if platform is None else platform
    candidates = []
    if platform == "win32":
        local = env.get("LOCALAPPDATA")
        if local:
            candidates.append(
                pathlib.Path(local) / "Programs" / "Ollama" / "ollama.exe"
            )
    elif platform == "darwin":
        candidates.append(
            pathlib.Path("/Applications/Ollama.app/Contents/Resources/ollama")
        )
    else:
        candidates += [
            pathlib.Path("/usr/local/bin/ollama"),
            pathlib.Path("/usr/bin/ollama"),
        ]
    found = which("ollama.exe" if platform == "win32" else "ollama")
    if found and pathlib.Path(found).is_absolute() and pathlib.Path(found).parent != pathlib.Path.cwd():
        candidates.append(pathlib.Path(found))
    for candidate in candidates:
        if candidate.is_absolute() and candidate.is_file():
            return candidate
    return None


def is_online(timeout=2.5):
    try:
        with core.local_request("GET", "/api/version", timeout=timeout) as r:
            version = r.json().get("version")
            return isinstance(version, str) and bool(version.strip())
    except Exception:
        return False


def installed_models():
    """Installed *chat* models; embedding models cannot answer chats.

    A failed probe is not consent to download a multi-GB model.
    """
    # Capability-aware: a custom embedding model with an unknown name
    # must not count as the chat model first-run setup is looking for.
    return core.chat_models(core.models())


def needs_setup(models_out=None):
    """Return '' when ready, else 'install', 'start' or 'model'.

    models_out receives the installed chat models; readiness
    requires at least one (embedding-only installs still need setup).
    """
    if is_online():
        models = installed_models()
        if models_out is not None:
            models_out.extend(models)
        return "" if models else "model"
    return "start" if find_ollama() else "install"


def start_server(executable, cancel=None, on_verified=None):
    """Start ``ollama serve`` detached; it outlives this app, like the
    tray app would.  Returns the Popen handle."""
    if sys.platform == "win32":
        flags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
        )
        return _launch_windows(executable, "ollama.exe", ["serve"], flags,
                               cancel, on_verified, subprocess.Popen)
    _check_cancel(cancel)
    return subprocess.Popen(
        [str(executable), "serve"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def wait_online(timeout=90, interval=1.0, cancel=None, probe=is_online):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _check_cancel(cancel)
        ready = probe()
        _check_cancel(cancel)
        if ready:
            return True
        delay = max(0, min(interval, deadline - time.monotonic()))
        if cancel is not None:
            cancel.wait(delay)
        else:
            time.sleep(delay)
    _check_cancel(cancel)
    return False


def _validate_url(url):
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname not in ALLOWED_INSTALLER_HOSTS
            or parsed.port not in (None, 443) or parsed.username is not None):
        raise BootstrapError(f"Unexpected installer host: {parsed.hostname}")


def download_installer(dest, progress=None, cancel=None, get=None):
    """Stream the official Windows installer to ``dest`` (a .part file is
    renamed on success, so a cancelled download never looks complete)."""
    _check_cancel(cancel)
    if get is None:
        with requests.Session() as session:
            session.trust_env = False
            return download_installer(dest, progress, cancel, session.get)
    part = dest.with_suffix(dest.suffix + ".part")
    created = False
    try:
        url = INSTALLER_URL
        for _ in range(6):
            _check_cancel(cancel)
            _validate_url(url)
            with get(url, stream=True, timeout=(15, 30), allow_redirects=False) as response:
                _validate_url(response.url)
                response.raise_for_status()
                status = response.status_code
                if status in (301, 302, 303, 307, 308) and response.headers.get("Location"):
                    url = urllib.parse.urljoin(response.url, response.headers["Location"])
                    continue
                if status != 200:
                    raise BootstrapError(f"Unexpected installer response: {status}")
                total = int(response.headers.get("Content-Length") or 0)
                done = 0
                with part.open("xb") as f:
                    created = True
                    for chunk in response.iter_content(1024 * 256):
                        _check_cancel(cancel)
                        if not chunk:
                            continue
                        if done + len(chunk) > 4 * 1024**3:
                            raise BootstrapError("Installer too large")
                        f.write(chunk)
                        done += len(chunk)
                        if progress:
                            percent = done * 100 // total if total else -1
                            progress("download_installer", min(100, percent))
                _check_cancel(cancel)
                if total and done != total:
                    raise BootstrapError("Incomplete installer download")
                break
        else:
            raise BootstrapError("Too many installer redirects")
        if part.stat().st_size == 0:
            raise BootstrapError("Downloaded installer is empty")
        part.replace(dest)
        return dest
    except BaseException:
        if created:
            part.unlink(missing_ok=True)
        raise


def _system_directory():
    if os.name != "nt":
        return pathlib.Path(r"C:\Windows\System32")  # For injected runners in tests.
    buf = ctypes.create_unicode_buffer(32768)
    length = ctypes.WinDLL("kernel32", use_last_error=True).GetSystemDirectoryW(buf, len(buf))
    if not 0 < length < len(buf):
        raise BootstrapError("Cannot locate Windows system directory")
    return pathlib.Path(buf.value)


def verify_signature(executable, run=None):
    """Require a valid Ollama Inc. Authenticode signature on installer or CLI."""
    run = subprocess.run if run is None else run
    script = (
        "$ErrorActionPreference = 'Stop';"
        "$env:PSModulePath = $PSHOME + '\\Modules';"
        "$s = Microsoft.PowerShell.Security\\Get-AuthenticodeSignature "
        "-LiteralPath $env:LOCALAGENT_EXECUTABLE;"
        "$s.Status.ToString(); $s.SignerCertificate.Subject"
    )
    system = _system_directory()
    powershell = system / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    # Do not inherit CLR profiler hooks or user module search paths.
    env = {key: os.environ[key] for key in ("TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA")
           if key in os.environ}
    env.update(LOCALAGENT_EXECUTABLE=str(executable), SYSTEMROOT=str(system.parent),
               WINDIR=str(system.parent), PATH=str(system),
               PSMODULEPATH=str(powershell.parent / "Modules"))
    try:
        result = run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
            executable=str(powershell),
            cwd=str(powershell.parent),
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise BootstrapError(f"Could not verify executable signature: {exc}")
    lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
    if result.returncode != 0 or len(lines) != 2 or lines[0] != "Valid":
        raise BootstrapError("Invalid executable signature")
    # Ignore commas inside quoted DN values, which can resemble another attribute.
    subject = re.sub(r'"[^"]*"', '""', lines[1])
    organizations = re.findall(r"(?:^|, )O=([^,]*)", subject, re.I | re.ASCII)
    if len(organizations) != 1 or organizations[0].lower() != "ollama inc.":
        raise BootstrapError(f"Executable signer is not Ollama Inc.: {lines[1]}")


@contextmanager
def _hold_executable(path):
    """Share only reads until CreateProcess has opened the verified file."""
    if os.name != "nt":
        yield
        return
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    create.restype = w.HANDLE
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT
    handle = create(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield
    finally:
        kernel.CloseHandle(handle)


def _launch_windows(path, filename, args, flags, cancel, on_verified, popen):
    _check_cancel(cancel)
    path = pathlib.Path(path)
    if (not path.is_absolute() or path.name.lower() != filename.lower()
            or path.drive.startswith("\\\\") or ".." in path.parts):
        raise BootstrapError("Unexpected Ollama executable path")
    try:
        before = regular_file_info(path)
        with _hold_executable(path):
            verify_signature(path)
            _check_cancel(cancel)
            if on_verified:
                on_verified()
            after = regular_file_info(path)
            if (not os.path.samestat(before, after) or before.st_mtime_ns != after.st_mtime_ns
                    or before.st_size != after.st_size):
                raise BootstrapError("Ollama executable changed during verification")
            _check_cancel(cancel)
            return popen([str(path), *args], executable=str(path), cwd=str(path.parent),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=flags)
    except (OSError, ValueError) as exc:
        raise BootstrapError(f"Cannot verify or launch Ollama: {exc}") from exc


def install_windows(installer, cancel=None, popen=None, on_verified=None):
    popen = subprocess.Popen if popen is None else popen
    proc = _launch_windows(installer, "OllamaSetup.exe", SILENT_INSTALL_ARGS,
                           getattr(subprocess, "CREATE_NO_WINDOW", 0), cancel, on_verified, popen)
    deadline = time.monotonic() + 1800
    while proc.poll() is None:
        if cancel is not None and cancel.is_set():
            proc.kill()
            proc.wait(timeout=10)
            raise BootstrapCancelled
        if time.monotonic() > deadline:
            proc.kill()
            proc.wait(timeout=10)
            raise BootstrapError("Ollama installer timed out")
        if cancel is None:
            time.sleep(0.5)
        else:
            cancel.wait(0.5)
    _check_cancel(cancel)
    if proc.returncode != 0:
        raise BootstrapError(f"Ollama installer failed (exit {proc.returncode})")


def pull_model(model=None, progress=None, cancel=None):
    """Pull via the local API, reusing core.stream's cancellation."""
    model = model or default_model()
    if core.cloud_model(model):
        raise BootstrapError("Cloud models are not supported")
    check_disk_space(model)
    for event in core.stream(
        "/api/pull",
        {"model": model, "stream": True},
        cancel=cancel,
        deadline=7200,
    ):
        if progress:
            status, percent = core.pull_progress(event)
            progress("pull", percent, status)


def ensure_ready(progress=None, cancel=None, model=None, expected_executable=None):
    """Provision engine + default model.  Returns the model name ready to
    use (an already-installed model is kept as-is)."""

    model = model or default_model()

    def report(stage, percent=-1, detail=""):
        _check_cancel(cancel)
        if progress:
            progress(stage, percent, detail)
            _check_cancel(cancel)

    _check_cancel(cancel)
    report("check")
    if not is_online():
        executable = find_ollama()
        if expected_executable is not None and executable != expected_executable:
            raise BootstrapError("Ollama path changed since approval. Retry setup.")
        if executable is None:
            if sys.platform != "win32":
                raise BootstrapError(
                    "Automatic Ollama installation is only supported on "
                    "Windows; install Ollama from https://ollama.com/download"
                )
            with tempfile.TemporaryDirectory(prefix="localagent-ollama-") as tmp:
                installer = pathlib.Path(tmp) / "OllamaSetup.exe"
                download_installer(
                    installer,
                    progress=lambda stage, percent: report(stage, percent),
                    cancel=cancel,
                )
                _check_cancel(cancel)
                report("verify")
                install_windows(installer, cancel=cancel, on_verified=lambda: report("install"))
            _check_cancel(cancel)
            executable = find_ollama()
            if executable is None and not is_online():
                raise BootstrapError("Ollama installed but ollama.exe not found")
        _check_cancel(cancel)
        if executable and not is_online():
            if sys.platform == "win32":
                report("verify", detail=str(executable))
                start_server(executable, cancel, lambda: report("start", detail=str(executable)))
            else:
                report("start", detail=str(executable))
                start_server(executable, cancel)
            if not wait_online(cancel=cancel):
                raise BootstrapError("Ollama did not start in time")
    _check_cancel(cancel)
    models = installed_models()
    _check_cancel(cancel)
    if models:
        report("done", 100)
        return model if model in models else models[0]
    report("pull", -1, model)
    pull_model(model, progress=progress, cancel=cancel)
    _check_cancel(cancel)
    models = installed_models()
    _check_cancel(cancel)
    if model not in models:
        raise BootstrapError(f"Model {model} did not appear after download")
    report("done", 100)
    return model


# --- first-run marker -------------------------------------------------------


def _marker(path):
    return JsonFile(path, {}, lambda data: isinstance(data, dict)
                    and all(type(data.get(key, False)) is bool
                            for key in ("setup_done", "setup_declined")))


def load_marker(path, recovery=None):
    """Marker data; a corrupt marker is quarantined and reset.

    Previously a corrupt setup.json read as {} (setup prompt every
    launch) while save_marker kept failing on the same file, so
    the prompt could never be dismissed.  The corrupt bytes stay
    in the backup; ``recovery`` (a list) receives "backup: reason"
    so the UI can show what happened."""
    marker = _marker(path)
    if marker.error:
        backup = quarantine(path)
        if backup is not None:
            if recovery is not None:
                recovery.append(f"{backup.name}: {marker.error}")
            marker = _marker(path)
            try:
                marker.commit({})
            except (OSError, ValueError):
                pass
    return marker.data


def save_marker(path, **values):
    marker = _marker(path)
    if marker.error and quarantine(path) is not None:
        marker = _marker(path)
    marker.commit({**marker.data, **values})
    return marker.data
