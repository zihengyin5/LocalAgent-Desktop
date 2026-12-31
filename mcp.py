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
import subprocess
import threading
import time

from storage import JsonFile

PROTOCOL = "2024-11-05"
MAX_LINE = 1024 * 1024
MAX_RESULT = 12000
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class McpError(ValueError):
    pass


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
            or path.stem.lower() in ("cmd", "powershell", "pwsh", "sh", "bash", "zsh", "regedit")
            or (not path.is_absolute() and ("/" in command or "\\" in command))
            or "\0" in command):
        raise McpError("Use a direct executable name or absolute path")
    if any(c in command for c in ";&|<>`$\n\r"):
        raise McpError("Shell syntax is not allowed in command")
    args = cfg.get("args", [])
    if (not isinstance(args, list) or len(args) > 32
            or not all(isinstance(a, str) and "\0" not in a and len(a) <= 1000 for a in args)):
        raise McpError("Invalid args")
    env = cfg.get("env", {})
    if (not isinstance(env, dict) or len(env) > 32
            or not all(ENV_RE.fullmatch(k) and isinstance(v, str) and "\0" not in v and len(v) <= 2000
                       for k, v in env.items())):
        raise McpError("Invalid env")
    cwd = cfg.get("cwd", "")
    if not isinstance(cwd, str) or len(cwd) > 500 or "\0" in cwd:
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

    def review(self):
        return "\n\n".join(startup_text(n, cfg) for n, cfg in self.enabled_servers().items())

    def enabled_servers(self):
        return {n: c for n, c in self.servers.items() if c["enabled"]}


def startup_text(name, cfg):
    return name + "\n" + json.dumps({"command": cfg["command"], "args": cfg.get("args", []),
                                    "cwd": cfg.get("cwd", ""), "environment keys": list(cfg.get("env", {}))})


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
        self.timeout = timeout
        self.proc = None
        self._id = 0
        self._lock = threading.Lock()
        self.tools = []
        self.server_info = {}

    def start(self, cancel=None):
        if cancel and cancel.is_set():
            raise McpError("Cancelled")
        self.cancel = cancel
        if self.proc is not None:
            return
        command = self.cfg["command"]
        resolved = command if pathlib.Path(command).is_absolute() else shutil.which(
            command + (".exe" if os.name == "nt" and not command.lower().endswith(".exe") else ""))
        if resolved:
            resolved = pathlib.Path(resolved)
            if (not resolved.is_absolute() or (os.name == "nt" and resolved.suffix.lower() != ".exe")
                    or (not pathlib.Path(command).is_absolute() and resolved.parent == pathlib.Path.cwd())):
                raise McpError("Use an absolute executable path")
            resolved = str(resolved.resolve(strict=True))
            validate_server(self.name, {**self.cfg, "command": resolved})
        if not resolved or not pathlib.Path(resolved).is_file():
            raise McpError("Command not found: " + command)
        cwd = self.cfg["cwd"] or None
        if cwd and not pathlib.Path(cwd).is_dir():
            raise McpError("Working directory not found")
        try:
            self.proc = subprocess.Popen(
                [resolved, *self.cfg["args"]],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, cwd=cwd, env=_minimal_env(self.cfg["env"]),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            raise McpError("Could not start server: " + str(exc))
        try:
            result = self._request("initialize", {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "LocalAgent Desktop", "version": "0.5.0"},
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
                for _ in range(256):
                    raw = proc.stdout.readline(MAX_LINE + 1)
                    if not raw or len(raw) > MAX_LINE:
                        return
                    msg = json.loads(raw)
                    if not isinstance(msg, dict) or msg.get("id") != payload["id"]:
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
        if not box:
            self.close()
            raise McpError("Server error or invalid response")
        return box[0]

    def _list_tools(self):
        tools, cursor = [], None
        for _ in range(10):
            params = {"cursor": cursor} if cursor else {}
            result = self._request("tools/list", params)
            if not isinstance(result.get("tools"), list):
                raise McpError("Invalid tool list")
            for tool in result["tools"]:
                if (isinstance(tool, dict) and isinstance(tool.get("name"), str)
                        and re.fullmatch(r"[a-zA-Z0-9_.-]{1,100}", tool["name"])):
                    tools.append(tool)
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return tools[:128]

    def call(self, tool, arguments, cancel=None):
        self.cancel = cancel
        if self.proc is None:
            raise McpError("Server disconnected")
        if tool not in {t["name"] for t in self.tools}:
            raise McpError("Unknown tool: " + tool)
        if not isinstance(arguments, dict):
            raise McpError("Tool arguments must be an object")
        result = self._request("tools/call",
                               {"name": tool, "arguments": arguments})
        return format_result(result)

    def close(self):
        proc, self.proc = self.proc, None
        if proc is None:
            return
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass

        def reap():
            proc.wait()
            for pipe in (proc.stdin, proc.stdout):
                try:
                    pipe.close()
                except (OSError, ValueError):
                    pass

        # A descendant may have inherited a pipe. Never block the UI on its lock.
        thread = threading.Thread(target=reap, daemon=True)
        thread.start()
        thread.join(0.1)


def format_result(result):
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
    text = "\n".join(parts).strip() or "(empty result)"
    if isinstance(result, dict) and result.get("isError"):
        text = "Tool error: " + text
    return text[:MAX_RESULT]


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
        self._map = {}

    def refresh(self, cancel=None):
        self.close()
        self.errors = {}
        self._map = {}
        specs = []
        for name, cfg in self.config.enabled_servers().items():
            if cancel and cancel.is_set():
                self.close()
                return []
            client = McpClient(name, cfg)
            try:
                client.start(cancel)
            except (ValueError, OSError, RecursionError) as exc:
                self.errors[name] = str(exc)
                continue
            self.clients[name] = client
            for tool in client.tools:
                exposed = tool_name(name, tool["name"])
                if exposed in self._map or len(specs) >= 128:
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
        return specs

    def owns(self, name):
        return name in self._map

    def call(self, name, arguments, cancel=None):
        server, tool = self._map[name]
        client = self.clients[server]
        if self.config.enabled_servers().get(server) != client.cfg:
            raise McpError("Server configuration changed")
        text = client.call(tool, arguments, cancel)
        for value in sorted(client.cfg["env"].values(), key=len, reverse=True):
            if value:
                text = text.replace(value, "[redacted]")[:MAX_RESULT]
        return text

    def describe(self, name, arguments):
        server, tool = self._map[name]
        return "MCP %s / %s\n%s" % (
            server, tool,
            json.dumps(arguments, sort_keys=True))

    def close(self):
        self._map = {}
        for client in self.clients.values():
            client.close()
        self.clients = {}
