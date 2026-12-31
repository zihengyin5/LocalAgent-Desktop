"""MCP (Model Context Protocol) stdio client.

Servers are user-configured local commands in mcp.json. Nothing runs until
the user enables MCP and approves each tool call. Commands execute without
a shell, with a minimal environment, per-call timeouts and capped output.
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import threading

from storage import JsonFile

PROTOCOL = "2024-11-05"
MAX_LINE = 1024 * 1024
MAX_RESULT = 12000
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
ENV_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class McpError(ValueError):
    pass


def validate_server(name, cfg):
    if not NAME_RE.match(name or ""):
        raise McpError("Invalid server name")
    if not isinstance(cfg, dict):
        raise McpError("Invalid server config")
    command = cfg.get("command")
    if not isinstance(command, str) or not command.strip() or len(command) > 500:
        raise McpError("Invalid command")
    if any(c in command for c in ";&|<>`$\n\r"):
        raise McpError("Shell syntax is not allowed in command")
    args = cfg.get("args", [])
    if (not isinstance(args, list) or len(args) > 32
            or not all(isinstance(a, str) and len(a) <= 1000 for a in args)):
        raise McpError("Invalid args")
    env = cfg.get("env", {})
    if (not isinstance(env, dict) or len(env) > 32
            or not all(ENV_RE.match(k) and isinstance(v, str) and len(v) <= 2000
                       for k, v in env.items())):
        raise McpError("Invalid env")
    cwd = cfg.get("cwd", "")
    if not isinstance(cwd, str) or len(cwd) > 500:
        raise McpError("Invalid cwd")
    return {"command": command.strip(), "args": list(args), "env": dict(env),
            "cwd": cwd, "enabled": bool(cfg.get("enabled", True))}


class McpConfig:
    def __init__(self, directory):
        self.file = JsonFile(pathlib.Path(directory) / "mcp.json", {"servers": {}},
                             lambda d: isinstance(d, dict)
                             and isinstance(d.get("servers"), dict))
        self.servers = {}
        data = self.file.data
        raw = data.get("servers") if isinstance(data, dict) else None
        if isinstance(raw, dict):
            for name, cfg in raw.items():
                try:
                    self.servers[name] = validate_server(name, cfg)
                except McpError:
                    continue

    @property
    def error(self):
        return self.file.error

    def _save(self):
        self.file.commit({"servers": self.servers})

    def add(self, name, cfg):
        self.servers[name] = validate_server(name, cfg)
        self._save()

    def remove(self, name):
        self.servers.pop(name, None)
        self._save()

    def set_enabled(self, name, enabled):
        if name in self.servers:
            self.servers[name]["enabled"] = bool(enabled)
            self._save()

    def enabled_servers(self):
        return {n: c for n, c in self.servers.items() if c["enabled"]}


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

    def start(self):
        if self.proc is not None:
            return
        command = self.cfg["command"]
        resolved = command if pathlib.Path(command).is_absolute() else shutil.which(command)
        if not resolved or not pathlib.Path(resolved).is_file():
            raise McpError("Command not found: " + command)
        cwd = self.cfg["cwd"] or None
        if cwd and not pathlib.Path(cwd).is_dir():
            raise McpError("Working directory not found")
        try:
            self.proc = subprocess.Popen(
                [resolved, *self.cfg["args"]],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, encoding="utf-8",
                errors="replace", cwd=cwd, env=_minimal_env(self.cfg["env"]),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            raise McpError("Could not start server: " + str(exc))
        threading.Thread(target=self._drain_stderr, daemon=True).start()
        try:
            result = self._request("initialize", {
                "protocolVersion": PROTOCOL,
                "capabilities": {},
                "clientInfo": {"name": "LocalAgent Desktop", "version": "0.5.0"},
            })
            self.server_info = result.get("serverInfo", {}) if isinstance(result, dict) else {}
            self._notify("notifications/initialized", {})
            self.tools = self._list_tools()
        except Exception:
            self.close()
            raise

    def _drain_stderr(self):
        try:
            for _ in self.proc.stderr:
                pass
        except (OSError, ValueError):
            pass

    def _send(self, payload):
        line = json.dumps(payload, ensure_ascii=False)
        if len(line) > MAX_LINE:
            raise McpError("Request too large")
        try:
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError) as exc:
            raise McpError("Server pipe closed: " + str(exc))

    def _notify(self, method, params):
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _request(self, method, params):
        with self._lock:
            self._id += 1
            request_id = self._id
            self._send({"jsonrpc": "2.0", "id": request_id,
                        "method": method, "params": params})
            return self._read_response(request_id)

    def _read_response(self, request_id):
        # Read with a deadline via a helper thread; a hung server is killed.
        box = {}

        def reader():
            try:
                while True:
                    line = self.proc.stdout.readline(MAX_LINE + 2)
                    if not line:
                        box["error"] = "Server exited"
                        return
                    if len(line) > MAX_LINE:
                        box["error"] = "Server response too large"
                        return
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(msg, dict) or msg.get("id") != request_id:
                        continue  # notification or unrelated message
                    box["msg"] = msg
                    return
            except (OSError, ValueError) as exc:
                box["error"] = str(exc)

        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        thread.join(self.timeout)
        if thread.is_alive():
            self.close()
            raise McpError("Server timed out after %ds" % self.timeout)
        if "error" in box:
            raise McpError(box["error"])
        msg = box["msg"]
        if "error" in msg:
            err = msg["error"]
            text = err.get("message") if isinstance(err, dict) else str(err)
            raise McpError("Server error: " + str(text)[:500])
        result = msg.get("result")
        return result if isinstance(result, dict) else {}

    def _list_tools(self):
        tools, cursor = [], None
        for _ in range(10):
            params = {"cursor": cursor} if cursor else {}
            result = self._request("tools/list", params)
            for tool in result.get("tools", []):
                if (isinstance(tool, dict) and isinstance(tool.get("name"), str)
                        and tool["name"]):
                    tools.append(tool)
            cursor = result.get("nextCursor")
            if not cursor:
                break
        return tools[:128]

    def call(self, tool, arguments):
        if self.proc is None:
            self.start()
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
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        for pipe in (proc.stdout, proc.stderr):
            try:
                pipe.close()
            except (OSError, ValueError):
                pass


def format_result(result):
    parts = []
    for item in result.get("content", []) if isinstance(result, dict) else []:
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
                parts.append("[resource: %s]" % resource.get("uri", ""))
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


class McpManager:
    """Lazily starts enabled servers and exposes their tools to the model."""

    def __init__(self, config):
        self.config = config
        self.clients = {}
        self.errors = {}
        self._map = {}

    def refresh(self):
        self.close()
        self.errors = {}
        self._map = {}
        specs = []
        for name, cfg in self.config.enabled_servers().items():
            client = McpClient(name, cfg)
            try:
                client.start()
            except (McpError, OSError) as exc:
                self.errors[name] = str(exc)
                continue
            self.clients[name] = client
            for tool in client.tools:
                exposed = tool_name(name, tool["name"])
                if exposed in self._map:
                    continue
                self._map[exposed] = (name, tool["name"])
                schema = tool.get("inputSchema")
                if not isinstance(schema, dict) or schema.get("type") != "object":
                    schema = {"type": "object", "properties": {}}
                specs.append({
                    "type": "function",
                    "function": {
                        "name": exposed,
                        "description": ("[MCP %s] %s" % (
                            name, str(tool.get("description", ""))[:500])),
                        "parameters": schema,
                    },
                })
        return specs

    def owns(self, name):
        return name in self._map

    def call(self, name, arguments):
        server, tool = self._map[name]
        return self.clients[server].call(tool, arguments)

    def describe(self, name, arguments):
        server, tool = self._map[name]
        return "MCP %s / %s\n%s" % (
            server, tool,
            json.dumps(arguments, ensure_ascii=False, indent=2)[:2000])

    def close(self):
        for client in self.clients.values():
            client.close()
        self.clients = {}
