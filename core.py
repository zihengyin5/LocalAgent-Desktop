from contextlib import contextmanager
import json, tempfile, math, threading, time
import ast, operator, pathlib, platform, subprocess
import psutil, requests
import os, shutil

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
        vram = float(m) / 1024
        free = float(available) / 1024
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
        names = [x["name"] for x in r.json()["models"]]
        if not all(isinstance(name, str) for name in names):
            raise ValueError("Invalid model list")
        return names


class StreamCancelled(Exception):
    pass


def stream(endpoint, payload, cancel=None, deadline=600):
    started = time.monotonic()
    with local_request(
        "POST", endpoint, json=payload, stream=True, timeout=(5, 300)
    ) as r:
        finished = threading.Event()
        if cancel is not None:
            def close_on_cancel():
                while not finished.is_set():
                    if cancel.wait(0.1):
                        try:
                            # Force a blocked recv() to return; close()
                            # alone can wait on the buffered reader.
                            r.raw._connection.sock.shutdown(2)
                        except Exception:
                            pass
                        r.close()
                        return

            watcher = threading.Thread(target=close_on_cancel, daemon=True)
            watcher.start()
        complete = False
        try:
            for line in r.iter_lines():
                if cancel is not None and cancel.is_set():
                    raise StreamCancelled
                if time.monotonic() - started > deadline:
                    raise RuntimeError("Ollama response timed out")
                if line:
                    x = json.loads(line)
                    if x.get("error"):
                        raise RuntimeError(x["error"])
                    complete = x.get("done") is True or x.get("status") == "success"
                    yield x
                    if complete:
                        finished.set()
                        return
        except Exception:
            finished.set()
            if cancel is not None and cancel.is_set():
                raise StreamCancelled from None
            raise
        finished.set()
        if cancel is not None and cancel.is_set():
            raise StreamCancelled
        if not complete:
            raise RuntimeError("Incomplete Ollama response")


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


def load(path):
    if not path.exists():
        return [[]]
    data = json.loads(path.read_text(encoding="utf8"))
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
    return chats


def save(path, chats):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = pathlib.Path(f.name)
        try:
            f.write(json.dumps({"chats": chats}, ensure_ascii=False).encode())
        except Exception:
            f.close()
            tmp.unlink()
            raise
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
