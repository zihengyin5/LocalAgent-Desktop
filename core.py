from contextlib import contextmanager
import json, math, threading, time
import ast, operator, pathlib, platform, subprocess
import psutil, requests
import os, shutil
from uuid import uuid4
from storage import write_json

BASE = "http://127.0.0.1:11434"


def hardware(sample_gpu=True):
    mem = psutil.virtual_memory()
    gpu = "—"
    load = free = None
    vram = 0
    try:
        if not sample_gpu:
            raise FileNotFoundError
        if os.name == "nt":
            executable = (
                pathlib.Path(os.environ["SystemRoot"]) / "System32" / "nvidia-smi.exe"
            )
        else:
            executable = shutil.which("nvidia-smi", path=os.defpath)
            if not executable:
                raise FileNotFoundError("nvidia-smi")
        s = subprocess.check_output(
            [
                str(executable),
                "--query-gpu=name,memory.total,memory.free,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=2,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stderr=subprocess.DEVNULL,
        )
        gpu, m, available, busy = s.splitlines()[0].rsplit(",", 3)
        total, unused = float(m) / 1024, float(available) / 1024
        if math.isfinite(total) and 0 <= unused <= total:
            vram, free = total, unused
        load = int(busy)
    except (KeyError, OSError, ValueError, IndexError, subprocess.SubprocessError):
        pass
    return {
        "cpu": platform.processor() or platform.machine(),
        "ram": round(mem.total / 2**30, 1),
        "available": round(mem.available / 2**30, 1),
        "ram_percent": mem.percent,
        "cpu_percent": psutil.cpu_percent(),
        "gpu_percent": load,
        "free_vram": free,
        "gpu": gpu,
        "vram": round(vram, 1),
    }


def recommend(h):
    # Leave room for the OS and context cache. Do not double count shared RAM.
    ram = min(h["ram"] * 0.75, h.get("available", h["ram"])) - 1
    free = h.get("free_vram")
    gpu = (free if free is not None else h["vram"] * 0.75) - 0.75
    budget = max(ram, gpu)
    for minimum, tag in [(12, "14b"), (6.5, "7b"), (3, "3b"), (1.6, "1.5b")]:
        if budget >= minimum:
            return "qwen2.5:" + tag
    return "qwen2.5:0.5b"


@contextmanager
def local_request(method, endpoint, **kwargs):
    # Keep messages and file excerpts on loopback even with a system proxy.
    with requests.Session() as client:
        client.trust_env = False
        with client.request(
            method, BASE + endpoint, allow_redirects=False, **kwargs
        ) as response:
            response.raise_for_status()
            if not 200 <= response.status_code < 300:
                raise RuntimeError("Unexpected Ollama response")
            yield response


def models():
    with local_request("GET", "/api/tags", timeout=5) as r:
        data = r.json()
        entries = data.get("models") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            raise ValueError("Invalid model list")
        names = []
        for entry in entries:
            name = entry.get("name") if isinstance(entry, dict) else None
            if not isinstance(name, str) or not name.strip():
                raise ValueError("Invalid model name")
            names.append(name)
        return names


class StreamCancelled(Exception):
    pass


def stream(endpoint, payload, cancel=None, deadline=600):
    if cancel is not None and cancel.is_set():
        raise StreamCancelled
    expires = time.monotonic() + deadline
    with local_request(
        "POST", endpoint, json=payload, stream=True, timeout=(5, 300)
    ) as r:
        finished = threading.Event()

        def close_on_cancel():
            while not finished.wait(0.1):
                if (cancel is None or not cancel.is_set()) and time.monotonic() < expires:
                    continue
                # Interrupt a blocked read without competing with the reader
                # to close its buffered response. Older urllib3 lacks shutdown.
                try:
                    r.raw.shutdown()
                except (AttributeError, OSError, RuntimeError, ValueError):
                    pass
                try:
                    sock = r.raw._connection.sock or r.raw._fp.fp.raw._sock
                    sock.shutdown(2)
                    sock.close()
                except (AttributeError, OSError):
                    pass  # Already closed or released by the reader.
                try:
                    r.close()
                except Exception:
                    pass
                return

        threading.Thread(target=close_on_cancel, daemon=True).start()
        try:
            for line in r.iter_lines():
                if cancel is not None and cancel.is_set():
                    raise StreamCancelled
                if time.monotonic() > expires:
                    raise RuntimeError("Ollama response timed out")
                if not line.strip():
                    continue
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise ValueError("Invalid Ollama response")
                if event.get("error"):
                    raise RuntimeError(event["error"])
                complete = (
                    event.get("status") == "success" if endpoint == "/api/pull"
                    else event.get("done") is True
                )
                yield event
                if complete:
                    return
            raise RuntimeError("Incomplete Ollama response")
        except Exception:
            if cancel is not None and cancel.is_set():
                raise StreamCancelled from None
            if time.monotonic() >= expires:
                raise RuntimeError("Ollama response timed out") from None
            raise
        finally:
            # Also stop the watcher if a consumer closes the generator at yield.
            finished.set()


def pull_progress(event):
    if not isinstance(event, dict):
        raise ValueError("Invalid pull response")
    if event.get("error"):
        raise ValueError(str(event["error"]))
    total = int(event.get("total") or 0)
    done = int(event.get("completed") or 0)
    percent = max(0, min(100, done * 100 // total)) if total > 0 else -1
    return str(event.get("status", ""))[:160], percent


OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.USub: operator.neg,
}


def calculate(s):
    if len(s) > 200:
        raise ValueError("Expression too long")

    def ev(n):
        if isinstance(n, ast.Constant) and type(n.value) in (int, float):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            return OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and type(n.op) is ast.USub:
            return -ev(n.operand)
        raise ValueError("Only arithmetic is supported")

    result = ev(ast.parse(s, mode="eval").body)
    if not math.isfinite(result):
        raise ValueError("Overflow")
    return result


def read_file(path):
    p = pathlib.Path(path)
    if p.suffix.lower() not in {".txt", ".md", ".csv", ".json", ".py", ".log"}:
        raise ValueError("Unsupported file type")
    if not p.is_file():
        raise ValueError("Regular files only")
    with p.open("rb") as f:
        return f.read(65536).decode("utf-8", errors="replace")


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "calculate",
            "description": "Evaluate arithmetic with + - * / and parentheses",
            "parameters": {
                "type": "object",
                "required": ["expression"],
                "properties": {"expression": {"type": "string"}},
            },
        },
    }
]


def tool_result(call, approve):
    f = call["function"]
    if f["name"] != "calculate":
        raise ValueError("Unknown tool")
    args = f["arguments"]
    if not isinstance(args, dict) or set(args) != {"expression"}:
        raise ValueError("Invalid arguments")
    expr = args["expression"]
    if (
        not isinstance(expr, str)
        or len(expr) > 200
        or not all(c in "0123456789.+-*/() " for c in expr)
    ):
        raise ValueError("Invalid expression")
    if not approve(expr):
        return "Permission denied"
    try:
        return str(calculate(expr))
    except (ValueError, SyntaxError, ArithmeticError):
        return "Invalid expression"


def conversation():
    return {"id": uuid4().hex, "plan": []}


def valid_state(state):
    return (
        isinstance(state, dict)
        and isinstance(state.get("id"), str) and bool(state["id"].strip())
        and isinstance(state.get("plan"), list)
        and all(isinstance(step, dict) and isinstance(step.get("text"), str)
                and isinstance(step.get("done"), bool) for step in state["plan"])
    )


def load(path, states=None):
    try:
        data = json.loads(path.read_text(encoding="utf8"))
    except FileNotFoundError:
        data = []
    chats = (
        [data]
        if isinstance(data, list)
        else data.get("chats") if isinstance(data, dict) else None
    )
    if not isinstance(chats, list) or not chats:
        raise ValueError("Invalid history")
    for chat in chats:
        if not isinstance(chat, list):
            raise ValueError("Invalid conversation")
        for m in chat:
            if (
                not isinstance(m, dict)
                or m.get("role") not in ("user", "assistant", "tool")
                or not isinstance(m.get("content"), str)
            ):
                raise ValueError("Invalid message")
    metadata = data.get("states") if isinstance(data, dict) else None
    if metadata is None:
        metadata = [conversation() for _ in chats]
    if (not isinstance(metadata, list) or len(metadata) != len(chats)
            or not all(map(valid_state, metadata))
            or len({c["id"] for c in metadata}) != len(chats)):
        raise ValueError("Invalid conversation metadata")
    if states is not None:
        states.extend(metadata)
    return chats


def save(path, chats, states=None):
    data = {"chats": chats}
    if states is not None:
        data["states"] = states
    write_json(path, data)
