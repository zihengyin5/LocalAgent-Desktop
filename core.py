from contextlib import contextmanager
import json, math, threading, time
import pathlib, platform, stat, subprocess
import psutil, requests
import os, shutil, queue, socket
from uuid import uuid4
from storage import (decode_json, note_migration, quarantine,
                     read_json, read_json_envelope,
                     regular_file_info, valid_text, write_json)
import branches
import tools

BASE = "http://127.0.0.1:11434"
MAX_REPLY = 4 * 1024 * 1024
# Search/filter inputs debounce typing by this much; clearing the
# field restores the full list immediately. Semantics unchanged.
SEARCH_DEBOUNCE_MS = 200


def debounce_immediate(text):
    return text == ""
_readers = threading.BoundedSemaphore(4)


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


def memory_budget(h):
    # Leave room for the OS and context cache. Do not double count shared RAM.
    ram = min(h["ram"] * 0.75, h.get("available", h["ram"])) - 1
    free = h.get("free_vram")
    gpu = (free if free is not None else h["vram"] * 0.75) - 0.75
    return max(ram, gpu)


def recommend(h):
    budget = memory_budget(h)
    for minimum, tag in [(12, "14b"), (6.5, "7b"), (3, "3b"), (1.6, "1.5b")]:
        if budget >= minimum:
            return "qwen2.5:" + tag
    return "qwen2.5:0.5b"


# Downloadable Ollama models offered in the catalog. Sizes are the approximate
# on-disk download in GiB; "need" is the memory budget (see memory_budget)
# below which the model will swap or fail to load. Capabilities are what the
# app relies on: tools = function calling / web search, vision = images,
# code / reasoning / embedding are descriptive. No cloud tags, ever.
MODEL_CATALOG = (
    # tag, size_gib, need_gib, category, capabilities
    ("qwen2.5:0.5b", 0.4, 1.0, "general", ("tools",)),
    ("qwen2.5:1.5b", 1.0, 1.6, "general", ("tools",)),
    ("qwen2.5:3b", 1.9, 3.0, "general", ("tools",)),
    ("qwen2.5:7b", 4.7, 6.5, "general", ("tools",)),
    ("qwen2.5:14b", 9.0, 12.0, "general", ("tools",)),
    ("qwen2.5:32b", 20.0, 24.0, "general", ("tools",)),
    ("qwen3:4b", 2.5, 4.0, "general", ("tools", "reasoning")),
    ("qwen3:8b", 5.2, 7.5, "general", ("tools", "reasoning")),
    ("qwen3:14b", 9.3, 12.0, "general", ("tools", "reasoning")),
    ("llama3.2:1b", 1.3, 2.0, "general", ("tools",)),
    ("llama3.2:3b", 2.0, 3.5, "general", ("tools",)),
    ("llama3.1:8b", 4.9, 7.0, "general", ("tools",)),
    ("gemma3:270m", 0.3, 0.6, "general", ("general",)),
    ("gemma3:1b", 0.8, 1.2, "general", ("general",)),
    ("gemma3:4b", 3.3, 5.0, "general", ("vision",)),
    ("gemma3:12b", 8.1, 11.0, "general", ("vision",)),
    ("gemma3:27b", 17.0, 19.0, "general", ("vision",)),
    ("gemma2:2b", 1.6, 2.4, "general", ("general",)),
    ("gemma2:9b", 5.4, 6.5, "general", ("general",)),
    ("gemma2:27b", 16.0, 18.0, "general", ("general",)),
    # OpenAI open-weight reasoning models (not ChatGPT; runs fully local).
    ("gpt-oss:20b", 14.0, 15.0, "reasoning", ("reasoning", "tools")),
    ("gpt-oss:120b", 65.0, 72.0, "reasoning", ("reasoning", "tools")),
    # Apple OpenELM has no official Ollama tag; this is a community GGUF
    # conversion of OpenELM-3B-Instruct (research licence, 2K context).
    ("tomasmcm/openelm:3b-intruct-q5_K_M", 2.2, 3.0, "general", ("general",)),
    ("llama3.3:70b", 43.0, 48.0, "general", ("tools",)),
    ("phi4-mini:3.8b", 2.5, 3.5, "reasoning", ("reasoning", "tools")),
    ("mistral-small3.1:24b", 15.0, 17.0, "general", ("vision", "tools")),
    ("phi4:14b", 9.1, 12.0, "general", ("reasoning",)),
    ("mistral:7b", 4.1, 6.0, "general", ("tools",)),
    ("deepseek-r1:7b", 4.7, 6.5, "reasoning", ("reasoning",)),
    ("deepseek-r1:14b", 9.0, 12.0, "reasoning", ("reasoning",)),
    ("qwen2.5vl:7b", 6.0, 8.0, "vision", ("vision",)),
    ("llava:7b", 4.7, 6.5, "vision", ("vision",)),
    ("minicpm-v:8b", 5.5, 7.5, "vision", ("vision",)),
    ("qwen2.5-coder:7b", 4.7, 6.5, "code", ("code", "tools")),
    ("qwen2.5-coder:14b", 9.0, 12.0, "code", ("code", "tools")),
    ("codellama:7b", 3.8, 5.5, "code", ("code",)),
    ("nomic-embed-text", 0.3, 0.8, "embedding", ("embedding",)),
    ("mxbai-embed-large", 0.7, 1.2, "embedding", ("embedding",)),
    ("bge-m3", 1.2, 2.0, "embedding", ("embedding",)),
)

CATALOG_CATEGORIES = ("general", "reasoning", "vision", "code", "embedding")


def catalog_budget(h):
    """Memory a downloaded model can actually use on this machine.

    Ollama splits a model across VRAM and system RAM (partial offload), so
    the pools add up; judging by max(RAM, VRAM) marked almost everything
    "too big" on a 16 GiB + 8 GiB laptop. Use total RAM, not the momentary
    free amount -- other apps can be closed, and a busy desktop should not
    make every model look impossible. Keep headroom for the OS/context.
    """
    usable_ram = h["ram"] * 0.70
    usable_vram = h.get("vram", 0) * 0.85
    return usable_ram + usable_vram


def catalog_fit(entry, h):
    """'fits', 'tight' or 'too_big' for a catalog entry on this hardware."""
    budget = catalog_budget(h)
    if budget >= entry[2]:
        return "fits"
    if budget >= entry[2] * 0.80:
        return "tight"
    return "too_big"


class _JsonReply:
    def __init__(self, response, expires=None):
        self.response = response
        self.expires = expires

    def json(self):
        body = bytearray()
        for chunk in self.response.iter_content(chunk_size=65536):
            if self.expires is not None and time.monotonic() >= self.expires:
                raise TimeoutError("Ollama response timed out")
            if len(body) + len(chunk) > MAX_REPLY:
                raise ValueError("Oversized Ollama response")
            body.extend(chunk)
        if self.expires is not None and time.monotonic() >= self.expires:
            raise TimeoutError("Ollama response timed out")
        return decode_json(body)


@contextmanager
def local_request(method, endpoint, **kwargs):
    # Keep messages and file excerpts on loopback even with a system proxy.
    # ``deadline`` is a total budget in seconds, unlike requests' timeout
    # (connect/read inactivity): a trickling body must not outlive it.
    deadline = kwargs.pop("deadline", None)
    expires = None
    if deadline is not None:
        if deadline <= 0:
            raise TimeoutError("Ollama response timed out")
        expires = time.monotonic() + deadline
        timeout = kwargs.get("timeout")
        if isinstance(timeout, tuple):
            kwargs["timeout"] = tuple(max(0.01, min(float(v), deadline))
                                      for v in timeout)
        elif timeout is not None:
            kwargs["timeout"] = max(0.01, min(float(timeout), deadline))
        else:
            kwargs["timeout"] = deadline
    with requests.Session() as client:
        client.trust_env = False
        streaming = kwargs.pop("stream", False)
        with client.request(
            method, BASE + endpoint, allow_redirects=False, stream=True, **kwargs
        ) as response:
            if not 200 <= response.status_code < 300:
                # Surface Ollama's own reason (e.g. "model does not support
                # tools") instead of a bare HTTP status the user cannot act on.
                detail = ""
                try:
                    body = bytearray()
                    for chunk in response.iter_content(chunk_size=4096):
                        if expires is not None and time.monotonic() >= expires:
                            raise TimeoutError("Ollama response timed out")
                        body.extend(chunk)
                        if len(body) > 8192:
                            break
                    parsed = decode_json(bytes(body[:8192]))
                    if isinstance(parsed, dict) and isinstance(parsed.get("error"), str):
                        detail = "".join(
                            c for c in parsed["error"] if c.isprintable()
                        )[:300]
                except TimeoutError:
                    raise
                except Exception:
                    detail = ""
                raise RuntimeError(
                    f"Ollama {response.status_code}: {detail or 'request rejected'}"
                )
            yield response if streaming else _JsonReply(response, expires)


def cloud_model(name):
    tag = name.strip().casefold().removesuffix(":latest")
    return tag.endswith((":cloud", "-cloud"))


def model_tag(name):
    return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"


def _model_key(name):
    # Expand aliases only for rejecting conflicts. A positive match still
    # requires the installed spelling, apart from the implicit latest tag.
    tag = model_tag(name).casefold().removeprefix("registry.ollama.ai/")
    return tag.removeprefix("library/") if tag.count("/") == 1 else tag


_EMBEDDING_BASES = {
    entry[0].split(":")[0].casefold()
    for entry in MODEL_CATALOG if entry[3] == "embedding"
} | {"all-minilm", "snowflake-arctic-embed", "paraphrase-multilingual"}


def embedding_model(name):
    """True for known embedding-only models (never chat-capable).

    Catalog embedding tags are authoritative; the name heuristic covers
    other Ollama embedding models (mxbai-embed-large, *-embed-*,
    all-minilm) that used to be counted as chat models because only
    nomic-embed-text was excluded.  Unknown custom names are settled by
    the /api/show capabilities check in the UI prepare step.
    """
    if not isinstance(name, str) or not name.strip():
        return False
    base = _model_key(name).split(":")[0].rsplit("/", 1)[-1]
    return (base in _EMBEDDING_BASES or "embed" in base
            or base.startswith("bge-") or "minilm" in base)


def models(timeout=5):
    with local_request("GET", "/api/tags", timeout=(2, 5),
                       deadline=timeout) as r:
        return local_model_names(r.json())


def local_model_names(data):
    entries = data.get("models") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise ValueError("Invalid model list")
    names, remote = [], set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Invalid model entry")
        name = entry.get("name")
        alias = entry.get("model", name)
        if not all(valid_text(n, 512) and n == n.strip() and n.isprintable()
                   for n in (name, alias)):
            raise ValueError("Invalid model name")
        if not all(isinstance(entry.get(k, ""), str) for k in ("remote_host", "remote_model")):
            raise ValueError("Invalid remote model metadata")
        if (entry.get("remote_host") or entry.get("remote_model")
                or cloud_model(name) or cloud_model(alias)):
            remote.update((_model_key(name), _model_key(alias)))
        elif _model_key(name) != _model_key(alias):
            raise ValueError("Inconsistent model names")
        else:
            names.append(name)
    return [name for name in names if _model_key(name) not in remote]


class LocalModelError(ValueError):
    pass


def require_local_model(name, installed=None, timeout=None):
    if isinstance(name, str) and name.strip() and not cloud_model(name):
        names = (models(timeout=timeout if timeout is not None else 5)
                 if installed is None else installed)
        if model_tag(name) in {model_tag(n) for n in names}:
            return
    raise LocalModelError("Local model unavailable. Choose an installed local model.")


_capabilities = {}
_capabilities_unknown_until = {}
_UNKNOWN_CAPABILITIES_TTL = 60.0


def forget_capabilities(name=None):
    """Drop cached capabilities after a model is deleted or re-pulled.

    The same tag can be replaced by a different build, so a cached answer
    must not outlive the install it described.
    """
    if name is None:
        _capabilities.clear()
        _capabilities_unknown_until.clear()
        return
    for key in {name, model_tag(name)}:
        _capabilities.pop(key, None)
        _capabilities_unknown_until.pop(key, None)


def cached_capabilities(name):
    """Capabilities already probed, or None; never touches the network.

    UI-thread callers use this so a custom embedding model whose
    capabilities were probed on a worker thread is not presented as a
    chat model just because its name matches no known embedding tag.
    """
    if not isinstance(name, str):
        return None
    return _capabilities.get(model_tag(name))


def known_non_chat(name):
    """True when name or probed capabilities prove it cannot chat."""
    caps = cached_capabilities(name)
    return embedding_model(name) or (caps is not None and "completion" not in caps)


def chat_models(names):
    """Installed models that can chat, probing capabilities.

    Name heuristics miss custom embedding models (e.g. a locally built
    "custom1" with only the embedding capability), which first-run
    setup then mistook for a chat model and skipped provisioning.
    Unknown capabilities (older Ollama) keep the model: absence of
    evidence is not proof it cannot chat.  Call off the UI thread.
    """
    chat = []
    for name in names:
        if embedding_model(name):
            continue
        try:
            caps = model_capabilities(name, installed=names)
        except Exception:
            caps = None
        if caps is None or "completion" in caps:
            chat.append(name)
    return chat


def model_capabilities(name, installed=None, timeout=5):
    """Capabilities from /api/show, or None when Ollama does not report them.

    Vision models such as qwen2.5vl report no "tools" capability and Ollama
    rejects any /api/chat request that carries tools with HTTP 400, so the
    caller must know before sending instead of failing the whole turn.
    """
    # "qwen2.5" and "qwen2.5:latest" are the same install; share one entry.
    key = model_tag(name) if isinstance(name, str) else name
    if key in _capabilities:
        return _capabilities[key]
    if time.monotonic() < _capabilities_unknown_until.get(key, 0):
        # Older Ollama builds never report capabilities. Do not pay an
        # /api/show round trip on every turn; retry after the TTL in case
        # Ollama was upgraded or the model was replaced meanwhile.
        return None
    if timeout is not None and timeout <= 0:
        raise TimeoutError("Ollama response timed out")
    started = time.monotonic()
    require_local_model(name, installed, timeout=timeout)
    remaining = (None if timeout is None
                 else timeout - (time.monotonic() - started))
    if remaining is not None and remaining <= 0:
        raise TimeoutError("Ollama response timed out")
    try:
        with local_request("POST", "/api/show", json={"model": name},
                           timeout=(2, 5), deadline=remaining) as r:
            data = r.json()
    except TimeoutError:
        raise
    except Exception:
        _capabilities_unknown_until[key] = time.monotonic() + _UNKNOWN_CAPABILITIES_TTL
        return None
    caps = data.get("capabilities") if isinstance(data, dict) else None
    if not isinstance(caps, list) or not all(isinstance(c, str) for c in caps):
        _capabilities_unknown_until[key] = time.monotonic() + _UNKNOWN_CAPABILITIES_TTL
        return None
    result = frozenset(caps)
    _capabilities[key] = result
    _capabilities_unknown_until.pop(key, None)
    return result


class StreamCancelled(Exception):
    pass


def _response_parts(response):
    """Yield body parts promptly without byte-by-byte reads.

    Chunked HTTP delivers partial chunks promptly via iter_content.
    For a non-chunked body, urllib3 read() blocks until the full
    requested size arrives, which would delay the first token; the
    old workaround (iter_content(1)) read a large reply one byte at
    a time.  read1() returns whatever one raw read delivers, so use
    it in bulk for real urllib3 responses and fall back to large
    iter_content chunks for anything else.
    """
    headers = getattr(response, "headers", None) or {}
    try:
        chunked = headers.get("Transfer-Encoding", "").lower() == "chunked"
    except AttributeError:
        chunked = False
    raw = getattr(response, "raw", None)
    if not chunked and type(raw).__module__.startswith("urllib3"):
        while True:
            part = raw.read1(65536, decode_content=True)
            if not part:
                return
            yield part
    else:
        yield from response.iter_content(chunk_size=65536)


def records(response, stopped):
    """Bound incomplete NDJSON records before they can grow without limit."""
    pending = bytearray()
    total = 0
    for part in _response_parts(response):
        if stopped.is_set():
            return
        total += len(part)
        if total > 128 * 1024 * 1024:
            raise ValueError("Oversized Ollama response")
        for piece in part.splitlines(keepends=True):
            pending.extend(piece)
            if len(pending) > 1024 * 1024:
                raise ValueError("Oversized Ollama record")
            if piece.endswith(b"\n"):
                yield bytes(pending)
                pending.clear()
    if pending:
        yield bytes(pending)


def _without_tools(payload):
    """Same conversation with every tool artefact removed for plain chat."""
    retry = {k: v for k, v in payload.items() if k != "tools"}
    messages = []
    for message in retry.get("messages", []):
        if not isinstance(message, dict):
            messages.append(message)
            continue
        plain = {k: v for k, v in message.items()
                 if k not in ("tool_calls", "tool_name")}
        if plain.get("role") == "tool":
            plain["role"] = "user"
        messages.append(plain)
    retry["messages"] = messages
    return retry


def stream(endpoint, payload, cancel=None, deadline=600):
    if cancel is not None and cancel.is_set():
        raise StreamCancelled
    # Check the exact model sent, including direct callers and tool follow-ups.
    original = payload
    payload = dict(payload)
    payload.pop("tools_unsupported", None)
    if endpoint == "/api/chat":
        if embedding_model(payload.get("model")):
            raise LocalModelError(
                "Embedding models cannot chat. Choose an installed local chat model.")
        require_local_model(payload.get("model"))
    elif endpoint == "/api/pull":
        if cloud_model(payload["model"]):
            raise LocalModelError("Cloud models are not supported")
    else:
        raise ValueError("Unsupported streaming endpoint")
    sent = 0
    expires = time.monotonic() + deadline
    try:
        for event in _stream(endpoint, payload, cancel, deadline):
            sent += 1
            yield event
    except RuntimeError as exc:
        # Older Ollama builds do not report capabilities; a model without
        # tool support then fails the first request before any token. Retry
        # once as plain chat and flag it so the UI can warn honestly instead
        # of silently pretending web/tools were available.
        if (endpoint != "/api/chat" or sent or "tools" not in payload
                or "does not support tools" not in str(exc)):
            raise
        # The retry resends the whole history: re-verify the model is
        # still an installed local chat model, exactly like the first
        # attempt.  It may have been deleted or replaced by a remote
        # alias while the first request was in flight.
        if embedding_model(payload.get("model")):
            raise LocalModelError(
                "Embedding models cannot chat. Choose an installed local chat model.")
        require_local_model(payload.get("model"))
        original["tools_unsupported"] = True
        # The tools-unsupported retry shares the original deadline;
        # it must not double the total wait.
        remaining = expires - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("Ollama response timed out")
        yield from _stream(endpoint, _without_tools(payload), cancel, remaining)


def _stream(endpoint, payload, cancel=None, deadline=600):
    if cancel is not None and cancel.is_set():
        raise StreamCancelled
    expires = time.monotonic() + deadline
    lines = queue.Queue(32)
    stopped = threading.Event()
    responses = []

    def publish(value):
        while not stopped.is_set():
            try:
                lines.put(value, timeout=0.1)
                return
            except queue.Full:
                continue

    def reader():
        try:
            with local_request("POST", endpoint, json=payload, stream=True,
                               timeout=(5, 90), deadline=deadline) as response:
                responses.append(response)
                if stopped.is_set():
                    return
                for line in records(response, stopped):
                    publish(line)
            publish(None)
        except Exception as exc:
            # The read timeout is clamped to the remaining deadline,
            # so a stalled body surfaces here as a raw urllib3/
            # requests timeout racing the deadline check below.
            # Both mean the same thing to the caller.
            if (isinstance(exc, (TimeoutError, requests.Timeout))
                    or time.monotonic() >= expires):
                publish(RuntimeError("Ollama response timed out"))
            else:
                publish(exc)
        finally:
            _readers.release()

    thread = threading.Thread(target=reader, daemon=True)
    # Cancel can return before a stalled connection delivers its
    # headers; wait briefly for a closing reader instead of
    # refusing immediately after repeated cancels.  The wait is
    # cancel/deadline aware: a user cancel during it is a cancel,
    # not a "still closing" error, and it never consumes a slot.
    wait_until = min(expires, time.monotonic() + 2.0)
    while not _readers.acquire(timeout=0.1):
        if cancel is not None and cancel.is_set():
            raise StreamCancelled
        if time.monotonic() >= expires:
            raise RuntimeError("Ollama response timed out")
        if time.monotonic() >= wait_until:
            raise RuntimeError("Previous Ollama requests are still closing. Wait a few seconds and retry.")
    try:
        thread.start()
    except RuntimeError:
        _readers.release()
        raise
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise StreamCancelled
            if time.monotonic() >= expires:
                raise RuntimeError("Ollama response timed out")
            try:
                line = lines.get(timeout=0.1)
            except queue.Empty:
                continue
            if line is None:
                break
            if isinstance(line, Exception):
                raise line
            if not line.strip():
                continue
            if cancel is not None and cancel.is_set():
                raise StreamCancelled
            event = decode_json(line)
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
    finally:
        stopped.set()
        if thread.is_alive() and responses:
            # Wake a blocked urllib3 read. The reader owns and closes the session.
            try:
                responses[0].raw._fp.fp.raw._sock.shutdown(socket.SHUT_RDWR)
            except (AttributeError, OSError, ValueError):
                pass
        thread.join(0.2)


def pull_progress(event):
    if not isinstance(event, dict):
        raise ValueError("Invalid pull response")
    if event.get("error"):
        raise ValueError(str(event["error"]))
    total = event.get("total", 0)
    done = event.get("completed", 0)
    if (type(total) is not int or type(done) is not int or min(total, done) < 0
            or not isinstance(event.get("status", ""), str)):
        raise ValueError("Invalid pull progress")
    percent = max(0, min(100, done * 100 // total)) if total > 0 else -1
    return str(event.get("status", ""))[:160], percent


def trim_overflow(messages, budget=24000):
    """True when even the kept tail (system + latest user turn)
    exceeds the budget: trim_messages cannot fix that without
    dropping the newest question, so Ollama would truncate
    silently and the UI must say so."""
    head = messages[:1] if messages and messages[0].get("role") == "system" else []
    rest = messages[len(head):]
    users = [i for i, m in enumerate(rest) if m.get("role") == "user"]
    if not users:
        return sum(len(m.get("content", "")) for m in messages) > budget
    tail = rest[users[-1]:]
    return sum(len(m.get("content", "")) for m in head + tail) > budget


def trim_messages(messages, budget=24000):
    """Keep a long conversation inside a local model's context window.

    Ollama silently truncates overflow, which can drop the system prompt
    or the newest question. Drop oldest turns instead, always keeping the
    system message, the latest user message and everything after it, and
    never orphaning a tool result from its assistant tool_calls turn.
    Budget is in characters (CJK tokenizes denser than English, so this
    stays conservative for the default 4-8K context models).
    """
    total = sum(len(m.get("content", "")) for m in messages)
    if total <= budget or len(messages) <= 2:
        return messages
    head = messages[:1] if messages[0].get("role") == "system" else []
    rest = messages[len(head):]
    users = [i for i, m in enumerate(rest) if m.get("role") == "user"]
    if not users:
        return messages
    latest = users[-1]
    tail = rest[latest:]
    kept = []
    used = sum(len(m.get("content", "")) for m in head + tail)
    # Walk backwards in whole turns: a user message plus its replies.
    i = latest
    while i > 0:
        j = i - 1
        while j > 0 and rest[j].get("role") != "user":
            j -= 1
        turn = rest[j:i]
        size = sum(len(m.get("content", "")) for m in turn)
        if used + size > budget:
            break
        kept = turn + kept
        used += size
        i = j
    if len(kept) == latest:
        return messages
    note = dict(role="system",
                content="[Earlier messages in this conversation were omitted "
                        "to fit the model's context window.]")
    return head + [note] + kept + tail


from calc import calculate  # re-exported for existing callers

ATTACHMENT_LIMIT = 65536


def read_file_excerpt(path):
    """Return (text, truncated) for a draft attachment.

    The 64 KiB cap stays, but truncation is reported to the caller
    instead of silently dropping the rest of the file."""
    text, truncated = _read_file(path)
    return text, truncated


def read_file(path):
    return _read_file(path)[0]


def _read_file(path):
    p = pathlib.Path(path)
    if (pathlib.PureWindowsPath(path).drive.startswith("\\\\") or ".." in p.parts
            or any(":" in part for part in p.parts if part != p.anchor)):
        raise ValueError("Select a local file without alternate streams")
    if p.suffix.lower() not in {".txt", ".md", ".csv", ".json", ".py", ".log"}:
        raise ValueError("Unsupported file type")
    info = regular_file_info(p)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    if os.name == "posix":
        flags |= os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(p, flags), "rb") as f:
        opened = os.fstat(f.fileno())
        if (not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                or not os.path.samestat(info, opened)):
            raise ValueError("Attachment changed while opening")
        raw = f.read(ATTACHMENT_LIMIT + 1)
        truncated = len(raw) > ATTACHMENT_LIMIT
        return raw[:ATTACHMENT_LIMIT].decode("utf-8", errors="replace"), truncated


TOOLS = tools.specs()


def tool_result(call, approve):
    """Compatibility entry point for calculator-only callers."""
    name, args = tools.parse_call(call)
    if name != "calculate":
        raise ValueError("Unknown tool")
    expression = tools.describe(name, args)
    if not approve(expression):
        return "Permission denied"
    try:
        return str(calculate(expression))
    except (ValueError, SyntaxError, ArithmeticError, RecursionError):
        return "Invalid expression"


def conversation():
    return {"id": uuid4().hex, "plan": [], "pinned": False,
            "archived": False, "favorite": False, "branches": []}


def valid_state(state):
    return (
        isinstance(state, dict)
        and valid_text(state.get("id"), 1200)
        and isinstance(state.get("plan"), list) and len(state["plan"]) <= 50
        and all(isinstance(step, dict) and valid_text(step.get("text"), 500)
                and isinstance(step.get("done"), bool) for step in state["plan"])
        # Library flags (v1.0); absent in pre-v1 histories = False.
        and all(type(state.get(key, False)) is bool
                for key in ("pinned", "archived", "favorite"))
        and ("title" not in state or valid_text(state["title"], 256))
        # Branch points (v1.0); absent in pre-branch histories.
        and branches.valid_branches(state.get("branches", []))
    )


def chat_title(chat, state=None, fallback="New chat"):
    if state and isinstance(state.get("title"), str) and state["title"].strip():
        return state["title"].strip()[:256]
    first = chat[0]["content"].partition("\n")[0] if chat else ""
    return first.strip()[:256] or fallback


CHAT_VIEWS = ("all", "favorites", "archived")


def chat_in_view(state, view):
    """Sidebar library view membership (v1.0).

    "favorites"/"archived" are explicit views, so they show their chats
    even when also archived/favorited; "all" defers to the search rule
    in chat_matches (archived hidden until searched)."""
    state = state or {}
    if view == "favorites":
        return bool(state.get("favorite"))
    if view == "archived":
        return bool(state.get("archived"))
    return True


def chat_matches(chat, state, needle, view="all"):
    """Full-text history search: title + every message body.

    Case-insensitive substring (works for CJK without tokenisation).
    Empty needle matches everything not archived in the "all" view;
    archived chats only surface there when the user actually searches,
    so the sidebar stays clean without hiding data. The favorites and
    archived views narrow first, then the same search applies."""
    if not chat_in_view(state, view):
        return False
    needle = (needle or "").strip().casefold()
    if not needle:
        return view != "all" or not (state and state.get("archived"))
    if needle in chat_title(chat, state, "").casefold():
        return True
    if any(needle in str(m.get("content", "")).casefold() for m in chat):
        return True
    # Preserved branch variants are part of the conversation too.
    return any(needle in text.casefold()
               for text in branches.variant_texts(state or {}))


def export_chat(chat, fmt="md", title="LocalAgent chat"):
    """Serialise one conversation for user-chosen export.

    Only role + content leave the profile: tool_calls metadata and
    internal flags (attachment/no_memory) are never exported."""
    messages = [{"role": m["role"], "content": m["content"]}
                for m in chat
                if isinstance(m, dict) and m.get("role") in ("user", "assistant", "tool")
                and isinstance(m.get("content"), str)]
    if fmt == "json":
        return json.dumps({"title": title, "messages": messages},
                          ensure_ascii=False, indent=2) + "\n"
    if fmt == "txt":
        lines = [title, ""]
        lines += [f"{m['role']}: {m['content']}" for m in messages]
        return "\n\n".join(lines) + "\n"
    if fmt == "md":
        lines = ["# " + " ".join(str(title).split()), ""]
        for m in messages:
            lines += [f"## {m['role']}", "", m["content"], ""]
        return "\n".join(lines)
    raise ValueError("Unsupported export format")


def export_filename(title, fmt="md"):
    """Safe default export name: no path separators or Windows-illegal
    characters, no trailing dots/spaces, bounded length."""
    name = "".join("-" if c in '<>:"/\\|?*' or ord(c) < 32 else c
                   for c in str(title)).strip(" .")[:80].strip(" .")
    return (name or "localagent-chat") + "." + fmt


def load(path, states=None):
    envelope = 2
    try:
        data, envelope = read_json_envelope(path)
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
                or any(type(m.get(key, False)) is not bool for key in ("attachment", "no_memory"))
            ):
                raise ValueError("Invalid message")
            m["content"].encode("utf8")
            if "tool_name" in m and not valid_text(m["tool_name"], 128):
                raise ValueError("Invalid tool name")
            if "tool_calls" in m:
                calls = m["tool_calls"]
                if (m["role"] != "assistant" or not isinstance(calls, list)
                        or len(calls) > 4):
                    raise ValueError("Invalid tool history")
                # Drop unreviewed metadata before replaying old tool requests.
                m["tool_calls"] = [tools.history_call(*tools.parse_call(call)) for call in calls]
    metadata = data.get("states") if isinstance(data, dict) else None
    if metadata is None:
        metadata = [conversation() for _ in chats]
    if isinstance(metadata, list):
        for state in metadata:
            if isinstance(state, dict) and "branches" in state:
                # Branches are auxiliary: malformed branch data (or a
                # preserved tool call that no longer parses) drops
                # the branches, never the whole history.
                if branches.sanitize(state) and not branches.sanitize_tool_calls(
                        state,
                        lambda call: tools.history_call(
                            *tools.parse_call(call))):
                    del state["branches"]
    if (not isinstance(metadata, list) or len(metadata) != len(chats)
            or not all(map(valid_state, metadata))
            or len({c["id"] for c in metadata}) != len(chats)):
        raise ValueError("Invalid conversation metadata")
    if states is not None:
        states.extend(metadata)
    if envelope < 2:
        # SECURITY.md promises migration on first read: legacy
        # plaintext / v1 chat history must not stay unencrypted
        # until the next send.  Rewrite the validated, normalised
        # document through the same atomic DPAPI path as save();
        # a failure keeps the original file and is surfaced via
        # the migration registry instead of failing the load.
        try:
            write_json(path, {"chats": chats, "states": metadata},
                       encrypt=True)
            note_migration(path, "")
        except Exception as exc:
            note_migration(path, f"{pathlib.Path(path).name}: {exc}")
    return chats


def load_recovering(path, states=None):
    """load() with a repair path for a corrupt history file.

    Returns (chats, recovery) where recovery is "" normally, or
    "backup-name: reason" when the corrupt file was quarantined
    (bytes kept) and a fresh empty history started.  Raises like
    load() when quarantine is impossible (permissions, links), so
    the caller falls back to read-only instead of overwriting."""
    try:
        return load(path, states), ""
    except ValueError as exc:
        backup = quarantine(path)
        if backup is None:
            raise
        if states is not None:
            states[:] = []
        return [[]], f"{backup.name}: {exc}"


def save(path, chats, states=None):
    data = {"chats": chats}
    if states is not None:
        data["states"] = states
    write_json(path, data, encrypt=True)
