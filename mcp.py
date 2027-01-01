"""MCP (Model Context Protocol) stdio client.

Testing or discovering tools runs user-configured programs with user privileges.
Tool invocation requires a separate approval. Commands execute without
a shell, with a minimal environment, per-call timeouts and capped output.
"""
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass

from privacy import sensitive, visible
from storage import JsonFile, decode_json
from version import __version__

PROTOCOL = "2024-11-05"
MAX_LINE = 1024 * 1024
MAX_RESULT = 12000
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
BLOCKED_ENV = {
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "SHELL", "BASH_ENV", "ENV",
    "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR",
    "IFS", "CDPATH", "GCONV_PATH", "LOCPATH", "LIBPATH", "SHLIB_PATH", "PSMODULEPATH",
    "NODE_OPTIONS", "NODE_PATH", "NODE_REPL_EXTERNAL_MODULE", "NODE_EXTRA_CA_CERTS",
    "NODE_TLS_REJECT_UNAUTHORIZED", "BUN_OPTIONS", "DENO_DIR", "OPENSSL_CONF",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
    "GIT_SSH", "GIT_SSH_COMMAND", "GIT_ASKPASS", "SSH_ASKPASS", "RUBYGEMS_GEMDEPS",
    "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS", "JAVA_HOME", "CLASSPATH",
    "RUBYOPT", "RUBYLIB", "GEM_PATH", "GEM_HOME", "PERL5OPT", "PERL5LIB", "PERLLIB",
    "PHPRC", "PHP_INI_SCAN_DIR", "DOTNET_STARTUP_HOOKS", "DOTNET_ADDITIONAL_DEPS",
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "__PYVENV_LAUNCHER__",
    "GIT_EXEC_PATH", "GIT_PROXY_COMMAND", "GIT_EXTERNAL_DIFF", "GIT_EDITOR", "GIT_PAGER",
    "GIT_SEQUENCE_EDITOR", "GIT_TEMPLATE_DIR",
}
BLOCKED_PREFIXES = ("LD_", "DYLD_", "PYTHON", "COR_", "CORECLR_", "NPM_CONFIG_", "GIT_CONFIG")
INTERPRETER = re.compile(r"(pythonw?|pypy|py|node(?:js)?|deno|bun|ruby|perl|php|pwsh|powershell)"
                         r"(?:\d+(?:\.\d+)*[tw]?)?", re.I)
PYTHON = {"python", "pythonw", "pypy", "py"}
BLOCKED_PROGRAMS = {
    "cmd", "powershell", "powershell_ise", "pwsh", "sh", "bash", "dash", "zsh",
    "ksh", "fish", "ash", "busybox", "wsl", "wslhost", "csh", "tcsh", "regedit", "wscript", "cscript", "mshta", "env",
    # Windows LOLBins: signed system binaries whose purpose here would
    # only be running arbitrary code/DLLs/installers.  No MCP server
    # legitimately launches through them.
    "rundll32", "regsvr32", "msiexec", "wmic", "msbuild", "installutil",
    "regasm", "regsvcs", "forfiles", "pcalua", "odbcconf", "cmstp",
    "mofcomp", "xwizard", "msdt", "hh", "control", "presentationhost",
    "openwith", "ieexec", "dfsvc", "certutil", "bitsadmin", "schtasks",
    "reg", "netsh", "sc", "at", "runas", "conhost", "dllhost",
}
# Package runners download and execute code at launch.  They are also
# the standard way to run MCP servers (npx/uvx), so they stay allowed
# but the startup review must say so in plain language.
PACKAGE_RUNNERS = {"npx", "bunx", "uvx", "pipx", "pnpm", "yarn", "uv", "deno", "bun"}
SECRET_ARG = re.compile(r"token|key|secret|password|passwd|bearer|authorization|credential", re.I)
SECRET_FLAG = re.compile(r"-{1,2}[\w.-]*(?:token|key|secret|password|passwd|bearer|auth(?:orization)?|credentials?)", re.I)


class McpError(ValueError):
    pass


def _runtime(command):
    match = INTERPRETER.fullmatch(command.name) or INTERPRETER.fullmatch(command.stem)
    return match[1].lower() if match else ""


def _python_target(args):
    """Identify the script or module before interpreting server-specific flags."""
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--":
            return index + 1, False
        if not arg.startswith("-") or arg == "-":
            return index, False
        # Clustered switches such as -IX consume the next argument too.
        option = re.match(r"^-[bBdEhiIOPqRsStuUvVx]*([cmWX])", arg)
        if option:
            if option[1] == "c":
                raise McpError("Inline interpreter code is not allowed. Use a script file.")
            separate = option.end() == len(arg)
            if option[1] == "m":
                return (index + 1 if separate else index), True
            index += 2 if separate else 1
        else:
            index += 2 if arg == "--check-hash-based-pycs" else 1
    return index, False


def _validate_interpreter(command, args):
    runtime = _runtime(command)
    if runtime in PYTHON:
        _python_target(args)
        return
    if not runtime:
        return
    for arg in args:
        option = arg.casefold()
        if (option.partition("=")[0] in ("--eval", "--print", "--command", "-command",
                                         "-encodedcommand", "--execute", "--run")
                or option.startswith(("-c", "-e"))
                or (runtime in ("deno", "bun") and option == "eval")
                or (runtime in ("node", "nodejs", "bun") and option.startswith("-p"))
                or (runtime == "php" and arg.startswith(("-r", "-R", "-B", "-E")))
                or (runtime in ("perl", "ruby", "node", "nodejs") and re.match(r"^-[anplw]+[eE]", arg))):
            raise McpError("Inline interpreter code is not allowed. Use a script file.")


def validate_server(name, cfg):
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise McpError("Invalid server name")
    if not isinstance(cfg, dict):
        raise McpError("Invalid server config")
    command = cfg.get("command")
    if not isinstance(command, str) or not command.strip() or len(command) > 500:
        raise McpError("Invalid command")
    if type(cfg.get("enabled", True)) is not bool:
        raise McpError("Invalid enabled flag")
    path = pathlib.Path(command.strip())
    if (path.suffix.lower() in (".cmd", ".bat", ".ps1", ".vbs", ".com")
            or path.stem.lower() in BLOCKED_PROGRAMS
            or path.name.endswith(".") or not path.name.isprintable()
            or path.drive.startswith("\\\\") or (path.drive and not path.is_absolute())
            or (not path.is_absolute() and ("/" in command or "\\" in command))
            or "\0" in command):
        raise McpError("Use a direct executable name or absolute path")
    if any(c in command for c in ";&|<>`$\n\r"):
        raise McpError("Shell syntax is not allowed in command")
    args = cfg.get("args", [])
    if (not isinstance(args, list) or len(args) > 32
            or not all(isinstance(a, str) and "\0" not in a and len(a) <= 1000 for a in args)):
        raise McpError("Invalid args")
    _validate_interpreter(path, args)
    env = cfg.get("env", {})
    if (not isinstance(env, dict) or len(env) > 32
            or not all(isinstance(k, str) and len(k) <= 128 and ENV_RE.fullmatch(k)
                       and k.upper() not in BLOCKED_ENV and not k.upper().startswith(BLOCKED_PREFIXES)
                       and isinstance(v, str) and "\0" not in v and len(v) <= 2000
                       for k, v in env.items())):
        raise McpError("Invalid env")
    cwd = cfg.get("cwd", "")
    if (not isinstance(cwd, str) or len(cwd) > 500 or "\0" in cwd
            or pathlib.Path(cwd).drive.startswith("\\\\")):
        raise McpError("Invalid cwd")
    try:
        json.dumps(cfg, ensure_ascii=False).encode("utf8")
    except (ValueError, TypeError, RecursionError):
        raise McpError("Invalid server configuration") from None
    return {"command": command.strip(), "args": list(args), "env": dict(env),
            "cwd": cwd, "enabled": bool(cfg.get("enabled", True))}


class McpConfig:
    def __init__(self, directory):
        self.file = JsonFile(pathlib.Path(directory) / "mcp.json", {"servers": {}},
                             lambda d: isinstance(d, dict)
                             and isinstance(d.get("servers"), dict))
        self.servers = {}
        try:
            raw = self.file.data["servers"]
            if len(raw) > 16:
                raise McpError("Too many servers")
            self.servers = {n: validate_server(n, cfg) for n, cfg in raw.items()}
        except McpError as exc:
            self.file.error = str(exc)

    @property
    def error(self):
        return self.file.error

    def _save(self, servers):
        if len(servers) > 16:
            raise McpError("Too many servers")
        self.file.commit({"servers": servers})
        self.servers = servers

    def add(self, name, cfg):
        self._save({**self.servers, name: validate_server(name, cfg)})

    def remove(self, name):
        self._save({n: c for n, c in self.servers.items() if n != name})

    def set_enabled(self, name, enabled):
        if name in self.servers:
            self.add(name, dict(self.servers[name], enabled=bool(enabled)))

    def enabled_servers(self):
        return {n: c for n, c in self.servers.items() if c["enabled"]}


def _resolve_command(command):
    path = pathlib.Path(command)
    if not path.is_absolute():
        suffix = ".exe" if os.name == "nt" and not command.lower().endswith(".exe") else ""
        found = shutil.which(command + suffix)
        if not found:
            raise McpError("Command not found: " + command)
        path = pathlib.Path(found)
        if not path.is_absolute() or path.parent == pathlib.Path.cwd():
            raise McpError("Use an absolute executable path")
    path = path.resolve(strict=True)
    if not path.is_file() or (os.name == "nt" and path.suffix.lower() != ".exe"):
        raise McpError("Use a direct executable")
    return str(path)


def _masked_args(args):
    shown = []
    hide_next = False
    for arg in args:
        key, sep, _ = arg.partition("=")
        flag = SECRET_FLAG.fullmatch(key)
        if hide_next:
            shown.append("[redacted]")
        elif flag:
            shown.append(key + "=[redacted]" if sep else key)
        elif SECRET_ARG.search(arg) or sensitive(arg):
            shown.append("[redacted]")
        else:
            shown.append(arg)
        hide_next = bool((flag and not sep) or re.search(
            r"(?:^|[\s:._-])(?:token|key|secret|password|passwd|bearer|authorization)[:=]?\s*$",
            arg, re.I))
    return shown


def _launch_warnings(command, args):
    """Plain-language risks the approval dialog must not bury in args."""
    warnings = []
    stem = pathlib.Path(command).stem.lower()
    runtime = _runtime(pathlib.Path(command))
    if stem in PACKAGE_RUNNERS:
        warnings.append(
            "Package runner: may download and execute code from the "
            "network at every launch, with your user privileges.")
    if any(re.match(r"https?://", a) for a in args):
        warnings.append("An argument is a remote URL; code or config "
                        "may be fetched from it.")
    if any(a in ("-r", "--require", "--import", "--loader",
                 "--experimental-loader") or a.startswith(("--require=",
                 "--import=", "--loader=")) for a in args) \
            or (runtime == "ruby" and any(a.startswith("-r") for a in args)) \
            or (runtime == "perl" and any(re.match(r"-[mM]", a) for a in args)) \
            or (runtime == "php" and any("auto_prepend" in a for a in args)):
        warnings.append("Preload flag: extra code runs before the server "
                        "script and is not covered by the script check.")
    if runtime in PYTHON:
        try:
            index, module = _python_target(args)
        except McpError:
            index, module = 0, False
        if module:
            warnings.append("Python module (-m): resolved from the "
                            "environment at launch, not a checked file.")
    if stem in ("java", "javaw") and "-jar" in args:
        warnings.append("Java archive (-jar): the jar file itself is "
                        "not integrity-checked.")
    if stem == "dotnet" and args and args[0] in ("exec", "run"):
        warnings.append("dotnet exec/run: the assembly/project is not "
                        "integrity-checked.")
    return warnings


@dataclass(frozen=True, repr=False)
class _Launch:
    command: str
    args: tuple
    cwd: str
    env: tuple
    file_id: tuple
    directory_id: tuple
    script: tuple | None

    def describe(self, name):
        details = {
            "command": self.command, "args": _masked_args(self.args),
            "cwd": self.cwd, "environment keys": [key for key, _ in self.env],
        }
        if self.script:
            details["script"] = self.script[0]
        warnings = _launch_warnings(self.command, self.args)
        if warnings:
            details["warnings"] = warnings
        # ensure_ascii=False keeps Chinese/Japanese paths readable in
        # the approval dialog; visible() escapes bidi/format controls.
        return name + "\n" + visible(json.dumps(details, ensure_ascii=False))


def _file_id(path):
    info = path.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _script_details(command, args, cwd):
    runtime = _runtime(pathlib.Path(command))
    if runtime in PYTHON:
        index, module = _python_target(args)
        if index >= len(args) or args[index] in ("", "-"):
            raise McpError("Specify a Python script or module")
    elif runtime and args and not args[0].startswith("-") and runtime not in ("deno", "bun"):
        index, module = 0, False
    else:
        return None
    target = args[index]
    if _masked_args(args)[index] != target or target == "[redacted]":
        raise McpError("Cannot approve a masked interpreter target")
    if module:
        return None
    if pathlib.Path(target).drive.startswith("\\\\"):
        raise McpError("Use a local script file")
    script = (cwd / target).resolve(strict=True)
    if not script.is_file():
        raise McpError("Use a script file")
    return str(script), _file_id(script)


def _launch_details(name, cfg):
    try:
        command = _resolve_command(cfg["command"])
        cwd = pathlib.Path(cfg["cwd"] or ".").resolve(strict=True)
        if not cwd.is_dir():
            raise McpError("Working directory not found")
        validate_server(name, {**cfg, "command": command, "cwd": str(cwd)})
        exe = _file_id(pathlib.Path(command))
        folder = cwd.stat()
        script = _script_details(command, cfg["args"], cwd)
    except (OSError, RuntimeError) as exc:
        raise McpError("Cannot resolve server: " + str(exc)) from exc
    return _Launch(command, tuple(cfg["args"]), str(cwd), tuple(cfg["env"].items()),
                   exe, (folder.st_dev, folder.st_ino), script)


def _configure_job_api(k):
    """Declare HANDLE prototypes for the job-object calls.

    Without argtypes/restype ctypes passes Python ints as C int and
    truncates the returned HANDLE to 32 bits, so on 64-bit Windows
    CreateJobObjectW/SetInformationJobObject/AssignProcessToJobObject
    can receive a mangled handle and fail (observed on CI runners,
    where handles are large) even though the same code worked on a
    desktop with small handle values.  Fail-closed then refused to
    start every MCP server.
    """
    import ctypes
    from ctypes import wintypes
    k.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.SetInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    k.SetInformationJobObject.restype = wintypes.BOOL
    k.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    k.AssignProcessToJobObject.restype = wintypes.BOOL
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    k.CloseHandle.restype = wintypes.BOOL
    return k


def _apply_job_limits(proc):
    """Windows Job Object: kill-on-close, process/memory caps.

    Returns the job handle, or None (with the failing stage and
    Win32 error recorded on ``proc._job_limit_error``) so the
    caller can fail closed with a diagnosable message.
    """
    if os.name != "nt":
        return None
    job = None
    k = None
    try:
        import ctypes
        from ctypes import wintypes
        k = _configure_job_api(ctypes.WinDLL("kernel32", use_last_error=True))
        job = k.CreateJobObjectW(None, None)
        if not job:
            proc._job_limit_error = (
                f"CreateJobObjectW failed (Win32 {ctypes.get_last_error()})")
            return None
        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD),("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),("PriorityClass", wintypes.DWORD),("SchedulingClass", wintypes.DWORD)]
        class Io(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount","WriteOperationCount","OtherOperationCount","ReadTransferCount","WriteTransferCount","OtherTransferCount")]
        class Ext(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", Basic),("IoInfo", Io),("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),("PeakProcessMemoryUsed", ctypes.c_size_t),("PeakJobMemoryUsed", ctypes.c_size_t)]
        ext = Ext()
        # KILL_ON_JOB_CLOSE 0x2000 | ACTIVE_PROCESS 0x8 | JOB_MEMORY 0x200
        ext.BasicLimitInformation.LimitFlags = 0x2000 | 0x8 | 0x200
        ext.BasicLimitInformation.ActiveProcessLimit = 32
        ext.JobMemoryLimit = 2 * 1024**3
        if not k.SetInformationJobObject(job, 9, ctypes.byref(ext), ctypes.sizeof(ext)):
            proc._job_limit_error = (
                f"SetInformationJobObject failed (Win32 {ctypes.get_last_error()})")
            return None
        if not k.AssignProcessToJobObject(job, int(proc._handle)):
            proc._job_limit_error = (
                f"AssignProcessToJobObject failed (Win32 {ctypes.get_last_error()})")
            return None
        handle, job = job, None  # ownership passes to the caller
        return handle
    except Exception as exc:
        proc._job_limit_error = f"{type(exc).__name__}: {exc}"
        return None
    finally:
        if job:
            # Any failure after CreateJobObjectW (including an
            # exception, not just a False return) closes the handle
            # instead of leaking a kill-on-close job per attempt.
            try:
                k.CloseHandle(job)
            except Exception:
                pass


CREATE_SUSPENDED = 0x00000004


def _resume_suspended(proc):
    """Resume a CREATE_SUSPENDED primary thread (Windows only).

    Popen does not expose the primary thread handle, so find the
    process's thread via a Toolhelp snapshot and ResumeThread it.
    Returns True on success; the caller kills the process on
    failure so a suspended server never lingers half-started."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)

        class ThreadEntry(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD),
                        ("cntUsage", wintypes.DWORD),
                        ("th32ThreadID", wintypes.DWORD),
                        ("th32OwnerProcessID", wintypes.DWORD),
                        ("tpBasePri", ctypes.c_long),
                        ("tpDeltaPri", ctypes.c_long),
                        ("dwFlags", wintypes.DWORD)]
        k.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
        k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k.Thread32First.argtypes = (wintypes.HANDLE,
                                    ctypes.POINTER(ThreadEntry))
        k.Thread32First.restype = wintypes.BOOL
        k.Thread32Next.argtypes = k.Thread32First.argtypes
        k.Thread32Next.restype = wintypes.BOOL
        k.OpenThread.argtypes = (wintypes.DWORD, wintypes.BOOL,
                                 wintypes.DWORD)
        k.OpenThread.restype = wintypes.HANDLE
        k.ResumeThread.argtypes = (wintypes.HANDLE,)
        k.ResumeThread.restype = wintypes.DWORD
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        k.CloseHandle.restype = wintypes.BOOL
        snapshot = k.CreateToolhelp32Snapshot(0x00000004, 0)  # SNAPTHREAD
        if not snapshot or snapshot == ctypes.c_void_p(-1).value:
            return False
        try:
            entry = ThreadEntry()
            entry.dwSize = ctypes.sizeof(entry)
            found = k.Thread32First(snapshot, ctypes.byref(entry))
            while found:
                if entry.th32OwnerProcessID == proc.pid:
                    # THREAD_SUSPEND_RESUME
                    thread = k.OpenThread(0x0002, False,
                                          entry.th32ThreadID)
                    if not thread:
                        return False
                    try:
                        # CREATE_SUSPENDED starts at suspend count 1;
                        # ResumeThread returns the previous count, so
                        # exactly 1 means this call resumed it.  0
                        # (already running) or 0xFFFFFFFF (error) are
                        # both failures: fail closed and kill it.
                        return k.ResumeThread(thread) == 1
                    finally:
                        k.CloseHandle(thread)
                entry.dwSize = ctypes.sizeof(entry)
                found = k.Thread32Next(snapshot, ctypes.byref(entry))
            return False
        finally:
            k.CloseHandle(snapshot)
    except Exception:
        return False


def _minimal_env(extra):
    env = {}
    for key in ("PATH", "SystemRoot", "SYSTEMROOT", "TEMP", "TMP", "HOME",
                "USERPROFILE", "LANG", "LC_ALL", "PATHEXT", "COMSPEC"):
        if key in os.environ:
            env[key] = os.environ[key]
    env.update(extra)
    return env


class McpClient:
    def __init__(self, name, cfg, timeout=30):
        self.name = name
        self.cfg = validate_server(name, cfg)
        self._reviewed = None
        self.timeout = timeout
        self.proc = None
        self._id = 0
        self._lock = threading.Lock()
        self.tools = []
        self.tools_truncated = False
        self._job = None
        self.server_info = {}

    def review(self):
        self._reviewed = None
        self._reviewed = _launch_details(self.name, self.cfg)
        return self._reviewed.describe(self.name)

    def start(self, cancel=None):
        if cancel and cancel.is_set():
            raise McpError("Cancelled")
        self.cancel = cancel
        if self.proc is not None:
            return
        launch, self._reviewed = self._reviewed, None
        if launch is None or launch != _launch_details(self.name, self.cfg):
            raise McpError("Server requires a new startup review")
        if cancel and cancel.is_set():
            raise McpError("Cancelled")
        try:
            self.proc = subprocess.Popen(
                [launch.command, *launch.args], executable=launch.command, shell=False,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, cwd=launch.cwd, env=_minimal_env(dict(launch.env)),
                start_new_session=os.name == "posix",
                # CREATE_SUSPENDED on Windows: the server must not
                # run (or spawn children) before the job limits are
                # assigned; resumed below, killed on any failure.
                creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0)
                               | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                               | (CREATE_SUSPENDED if os.name == "nt" else 0)),
            )
        except OSError as exc:
            raise McpError("Could not start server: " + str(exc))
        self._job = _apply_job_limits(self.proc)
        if os.name == "nt" and self._job is None:
            # Fail closed on Windows: an MCP server must not run
            # without the kill-on-close / process / memory limits
            # the approval dialog promises.
            detail = getattr(self.proc, "_job_limit_error", "")
            self.close()
            raise McpError("Could not apply Windows job limits; server not started"
                           + (f" ({detail})" if detail else ""))
        if os.name == "nt" and not _resume_suspended(self.proc):
            self.close()
            raise McpError("Could not resume MCP server; server not started")
        try:
            result = self._request("initialize", {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "LocalAgent Desktop", "version": __version__},
            })
            if result.get("protocolVersion") != PROTOCOL:
                raise McpError("Unsupported protocol version")
            self.server_info = result.get("serverInfo", {}) if isinstance(result, dict) else {}
            self._notify("notifications/initialized", {})
            self.tools = self._list_tools()
        except Exception:
            self.close()
            raise

    def _notify(self, method, params):
        self._exchange({"jsonrpc": "2.0", "method": method, "params": params})

    def _request(self, method, params):
        with self._lock:
            self._id += 1
            return self._exchange({"jsonrpc": "2.0", "id": self._id,
                                   "method": method, "params": params})

    def _exchange(self, payload):
        proc = self.proc
        line = (json.dumps(payload, allow_nan=False) + "\n").encode()
        if not proc or len(line) > MAX_LINE:
            raise McpError("Invalid request or closed server")
        box = []

        def exchange():
            try:
                # Include blocked writes in the same deadline as reads.
                proc.stdin.write(line)
                proc.stdin.flush()
                if "id" not in payload:
                    box.append({})
                    return
                remaining = 4 * MAX_LINE
                for _ in range(256):
                    raw = proc.stdout.readline(MAX_LINE + 1)
                    remaining -= len(raw)
                    if not raw or len(raw) > MAX_LINE or remaining < 0:
                        return
                    msg = decode_json(raw)
                    if not isinstance(msg, dict) or ("id" in msg and type(msg["id"]) is not int):
                        return
                    if msg.get("id") != payload["id"]:
                        continue
                    if msg.get("jsonrpc") != "2.0" or "error" in msg or "method" in msg:
                        return
                    if isinstance(msg.get("result"), dict):
                        box.append(msg["result"])
                    return
            except (OSError, ValueError, RecursionError):
                return

        if self.cancel and self.cancel.is_set():
            raise McpError("Cancelled")
        thread = threading.Thread(target=exchange, daemon=True)
        thread.start()
        end = time.monotonic() + self.timeout
        while thread.is_alive():
            if time.monotonic() >= end or (self.cancel and self.cancel.is_set()):
                self.close()
                raise McpError("Server timed out or cancelled")
            thread.join(0.05)
        if self.cancel and self.cancel.is_set():
            self.close()
            raise McpError("Cancelled")
        if not box:
            self.close()
            raise McpError("Server error or invalid response")
        return box[0]

    def _list_tools(self):
        tools, cursor = [], None
        self.tools_truncated = False
        for _ in range(10):
            params = {"cursor": cursor} if cursor else {}
            result = self._request("tools/list", params)
            if not isinstance(result.get("tools"), list):
                raise McpError("Invalid tool list")
            for tool in result["tools"]:
                if (isinstance(tool, dict) and isinstance(tool.get("name"), str)
                        and re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", tool["name"])):
                    tools.append(tool)
                    if len(tools) == 128:
                        # More may exist (this page or a nextCursor);
                        # flag it so refresh() can warn visibly.
                        self.tools_truncated = True
                        return tools
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return tools

    def call(self, tool, arguments, cancel=None):
        return self.call_with_status(tool, arguments, cancel)[0]

    def call_with_status(self, tool, arguments, cancel=None):
        """(text, status): isError is structured, never sniffed
        back out of the text prefix by the dispatcher."""
        self.cancel = cancel
        if self.proc is None:
            raise McpError("Server disconnected")
        if tool not in {t["name"] for t in self.tools}:
            raise McpError("Unknown tool: " + tool)
        if not isinstance(arguments, dict):
            raise McpError("Tool arguments must be an object")
        result = self._request("tools/call",
                               {"name": tool, "arguments": arguments})
        secrets = set(self.cfg["env"].values())
        args = self.cfg["args"]
        for arg, shown in zip(args, _masked_args(args)):
            if arg != shown:
                secrets.add(arg)
                key, _, value = arg.partition("=")
                if SECRET_ARG.search(key) or SECRET_FLAG.fullmatch(key):
                    secrets.add(value)
        return format_result_with_status(result, secrets)

    def close(self, wait=0.1):
        """Kill the process tree; return the reaper thread (or None).

        wait is the caller's join budget.  The manager passes wait=0
        for every client and then joins all reapers against one shared
        deadline, so cleaning up 16 servers costs ~0.1s of UI time
        instead of 16 x 0.1s.
        """
        proc, self.proc = self.proc, None
        job, self._job = getattr(self, '_job', None), None
        if job:
            try:
                import ctypes
                _configure_job_api(
                    ctypes.WinDLL("kernel32", use_last_error=True)).CloseHandle(job)
            except Exception: pass
        if proc is None:
            return None

        def reap():
            _kill_tree(proc)
            try:
                proc.wait(timeout=5)
            except Exception:
                # Tree kill did not land (or wait itself failed):
                # kill the leader directly rather than leaving a
                # hung reaper and a surviving server behind.
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    proc.wait(timeout=5)
                except Exception:
                    pass
            for pipe in (proc.stdin, proc.stdout):
                try:
                    pipe.close()
                except (OSError, ValueError):
                    pass

        # A descendant may have inherited a pipe. Never block the UI on its lock.
        thread = threading.Thread(target=reap, daemon=True)
        thread.start()
        if wait:
            thread.join(wait)
        return thread


def _kill_tree(proc):
    try:
        if os.name == "posix":
            # The group can outlive its leader, especially if a child holds stdout.
            os.killpg(proc.pid, signal.SIGKILL)
        elif os.name == "nt":
            taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                    "System32", "taskkill.exe")
            subprocess.run([taskkill, "/PID", str(proc.pid), "/T", "/F"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=True, timeout=2,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            proc.kill()
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
        except OSError:
            pass


def format_result(result, secrets=()):
    return format_result_with_status(result, secrets)[0]


def format_result_with_status(result, secrets=()):
    parts = []
    content = result.get("content", []) if isinstance(result, dict) else []
    for item in content if isinstance(content, list) else []:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "text" and isinstance(item.get("text"), str):
            parts.append(item["text"])
        elif kind == "resource":
            resource = item.get("resource", {})
            if isinstance(resource, dict) and isinstance(resource.get("text"), str):
                parts.append(resource["text"])
            else:
                parts.append("[resource omitted]")
        elif kind:
            parts.append("[%s content omitted]" % kind)
    if not parts and isinstance(result, dict) and "structuredContent" in result:
        parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    text = "\n".join(parts)
    # Match before stripping or truncating. NUL cannot occur in launch values
    # and prevents short values from expanding earlier replacement markers.
    for value in sorted(secrets, key=len, reverse=True):
        if value:
            text = text.replace(value, "\0")
    text = visible(text).strip() or "(empty result)"
    failed = isinstance(result, dict) and bool(result.get("isError"))
    if failed:
        text = "Tool error: " + text
    text = text[:MAX_RESULT].replace("\0", "[redacted]")[:MAX_RESULT]
    return text, "failed" if failed else "ok"


def tool_name(server, tool):
    clean = re.sub(r"[^A-Za-z0-9_-]", "_", tool)[:48]
    return "mcp__%s__%s" % (server, clean)


def safe_schema(schema, depth=0):
    """Forward structural hints only. Server prose is untrusted."""
    if not isinstance(schema, dict) or depth > 4:
        return {}
    kind = schema.get("type")
    if kind == "object":
        props = schema.get("properties")
        fields = {key: safe_schema(value, depth + 1)
                  for key, value in list(props.items())[:32]
                  if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", key)} if isinstance(props, dict) else {}
        required = schema.get("required")
        return {"type": kind, "properties": fields,
                "required": [k for k in fields if isinstance(required, list) and k in required]}
    if kind == "array":
        return {"type": kind, "items": safe_schema(schema.get("items"), depth + 1)}
    return {"type": kind} if kind in ("string", "boolean", "integer", "number") else {}


class McpManager:
    """Lazily starts enabled servers and exposes their tools to the model."""

    def __init__(self, config):
        self.config = config
        self.clients = {}
        self.errors = {}
        # Tools hidden by name-cleaning collisions or the 128 cap:
        # counted per server and surfaced, never silently dropped.
        self.warnings = {}
        self.dropped_tools = 0
        self._map = {}

    def review(self):
        """Return only clients whose complete startup details can be shown."""
        self.errors = {}
        clients, descriptions = [], []
        for name, cfg in self.config.enabled_servers().items():
            try:
                client = McpClient(name, cfg)
                descriptions.append(client.review())
                clients.append(client)
            except (OSError, ValueError) as exc:
                self.errors[name] = str(exc)
        return clients, "\n\n".join(descriptions)

    def refresh(self, reviewed, cancel=None):
        self.close()
        self.warnings = {}
        self.dropped_tools = 0
        specs = []
        for client in reviewed:
            if cancel and cancel.is_set():
                self.close()
                return []
            name = client.name
            try:
                if self.config.enabled_servers().get(name) != client.cfg:
                    raise McpError("Server configuration changed")
                client.start(cancel)
            except (ValueError, OSError, RecursionError) as exc:
                self.errors[name] = str(exc)
                continue
            self.clients[name] = client
            dropped = 0
            for tool in client.tools:
                exposed = tool_name(name, tool["name"])
                if exposed in self._map or len(specs) >= 128:
                    dropped += 1
                    continue
                self._map[exposed] = (name, tool["name"])
                schema = safe_schema(tool.get("inputSchema"))
                if not isinstance(schema, dict) or schema.get("type") != "object":
                    schema = {"type": "object", "properties": {}}
                specs.append({
                    "type": "function",
                    "function": {
                        "name": exposed,
                        "description": "User-configured MCP function " + exposed,
                        "parameters": schema,
                    },
                })
            if getattr(client, "tools_truncated", False):
                dropped += 1  # at least one more tool was not listed
            if dropped:
                self.dropped_tools += dropped
                self.warnings[name] = (
                    f"{dropped} tool(s) hidden: name collision after "
                    "cleaning or the 128-tool limit")
        return specs

    def owns(self, name):
        return name in self._map

    def call(self, name, arguments, cancel=None):
        return self.call_with_status(name, arguments, cancel)[0]

    def call_with_status(self, name, arguments, cancel=None):
        server, tool = self._map[name]
        client = self.clients[server]
        if self.config.enabled_servers().get(server) != client.cfg:
            raise McpError("Server configuration changed")
        return client.call_with_status(tool, arguments, cancel)

    def describe(self, name, arguments):
        server, tool = self._map[name]
        return "MCP %s / %s\n%s" % (
            server, tool,
            visible(json.dumps(arguments, sort_keys=True,
                               ensure_ascii=False)))

    def close(self):
        self._map = {}
        clients, self.clients = list(self.clients.values()), {}
        # Start every reaper first, then join against one shared
        # deadline: total UI block stays ~0.1s however many servers.
        reapers = [t for t in (c.close(wait=0) for c in clients) if t]
        deadline = time.monotonic() + 0.1
        for thread in reapers:
            thread.join(max(0, deadline - time.monotonic()))
