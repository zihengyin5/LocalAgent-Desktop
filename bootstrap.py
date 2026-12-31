"""First-run integrated setup: Ollama engine + default model.

LocalAgent Desktop is a client; Ollama is the inference engine.  Instead of
bundling a llama.cpp build (per-GPU binaries, GGUF management, a second
update channel), first launch provisions the official Ollama:

1. If the local API already answers, do nothing.
2. If Ollama is installed but not running, start ``ollama serve``.
3. On Windows, if it is missing, download the official installer from
   ollama.com, verify its Authenticode signature is valid and issued to
   Ollama Inc., then install silently (per-user, no admin rights).
4. If no model is installed, pull the default model.

Every step is cancellable and reports ``(stage, percent)`` progress, where
percent is -1 for indeterminate stages.  Nothing here runs without the
user confirming the setup prompt in the UI first.
"""

import json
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

DEFAULT_MODEL = "qwen2.5:7b"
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
            return bool(r.json().get("version"))
    except Exception:
        return False


def installed_models():
    # A failed probe is not consent to download a multi-GB model.
    return [n for n in core.models() if n.split(":")[0] != "nomic-embed-text"]


def needs_setup(models_out=None):
    """Return '' when ready, else 'install', 'start' or 'model'."""
    if is_online():
        models = installed_models()
        if models_out is not None:
            models_out.extend(models)
        return "" if models else "model"
    return "start" if find_ollama() else "install"


def start_server(executable):
    """Start ``ollama serve`` detached; it outlives this app, like the
    tray app would.  Returns the Popen handle."""
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
        )
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(
        [str(executable), "serve"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **kwargs,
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
                with part.open("wb") as f:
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
        part.unlink(missing_ok=True)
        raise


def verify_signature(installer, run=None):
    """Refuse to run an installer that is not validly signed by Ollama Inc.
    (the same check Ollama's own install.ps1 performs)."""
    run = subprocess.run if run is None else run
    script = (
        "$s = Get-AuthenticodeSignature -LiteralPath $env:LOCALAGENT_INSTALLER;"
        "Write-Output $s.Status;"
        "Write-Output $s.SignerCertificate.Subject"
    )
    env = dict(os.environ, LOCALAGENT_INSTALLER=str(installer))
    powershell = (
        pathlib.Path(env.get("SystemRoot", r"C:\Windows"))
        / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    )
    try:
        result = run(
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise BootstrapError(f"Could not verify installer signature: {exc}")
    lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
    if result.returncode != 0 or len(lines) < 2 or lines[0] != "Valid":
        raise BootstrapError("Installer signature is not valid; refusing to run it")
    if not re.search(r"(?:^|, )O=Ollama Inc\.(?:,|$)", lines[1], re.I):
        raise BootstrapError(f"Installer signer is not Ollama Inc.: {lines[1]}")


def install_windows(installer, cancel=None, popen=None):
    _check_cancel(cancel)
    popen = subprocess.Popen if popen is None else popen
    proc = popen(
        [str(installer), *SILENT_INSTALL_ARGS],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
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


def pull_model(model=DEFAULT_MODEL, progress=None, cancel=None):
    """Pull via the local API, reusing core.stream's cancellation."""
    for event in core.stream(
        "/api/pull",
        {"model": model, "stream": True},
        cancel=cancel,
        deadline=7200,
    ):
        if progress:
            status, percent = core.pull_progress(event)
            progress("pull", percent, status)


def ensure_ready(progress=None, cancel=None, model=DEFAULT_MODEL):
    """Provision engine + default model.  Returns the model name ready to
    use (an already-installed model is kept as-is)."""

    def report(stage, percent=-1, detail=""):
        _check_cancel(cancel)
        if progress:
            progress(stage, percent, detail)
            _check_cancel(cancel)

    _check_cancel(cancel)
    report("check")
    if not is_online():
        executable = find_ollama()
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
                verify_signature(installer)
                _check_cancel(cancel)
                report("install")
                install_windows(installer, cancel=cancel)
            _check_cancel(cancel)
            executable = find_ollama()
            if executable is None and not is_online():
                raise BootstrapError("Ollama installed but ollama.exe not found")
        _check_cancel(cancel)
        if executable and not is_online():
            report("start")
            start_server(executable)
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


def load_marker(path):
    try:
        data = json.loads(pathlib.Path(path).read_text(encoding="utf8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def save_marker(path, **values):
    path = pathlib.Path(path)
    data = load_marker(path)
    data.update(values)
    core.write_json(path, data)
    return data
