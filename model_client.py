"""Unified model access layer.

One interface for chat/stream/capabilities/embed/generate/list, backed
today by the local Ollama service through core's loopback-only
transport. The model name is always the user's manual selection,
passed through verbatim: this layer never switches models, and the
Ollama client rejects cloud/remote models so local data is never sent
off-device by default.

An OpenAI-compatible client is reserved behind the same interface but
is NOT implemented or enabled: every call raises ModelUnavailable and
describe() says so plainly, so nothing can pretend cloud access works.
Tests inject a fake transport; no network is touched here directly.
"""


class ModelUnavailable(RuntimeError):
    pass


class ModelClient:
    """Interface contract. Implementations must not switch models."""

    provider = "unknown"
    enabled = False
    is_local = False

    def describe(self):
        state = "enabled" if self.enabled else "not enabled"
        where = "local" if self.is_local else "remote"
        return f"{self.provider} ({where}, {state})"

    def _unavailable(self):
        raise ModelUnavailable(
            f"{self.provider} is not enabled in this build; "
            "no request was sent.")

    def chat_once(self, model, messages, tools=None, timeout=(2, 30),
                  options=None, deadline=None):
        self._unavailable()

    def stream_chat(self, payload, cancel=None, deadline=None):
        self._unavailable()

    def capabilities(self, model, timeout=5):
        self._unavailable()

    def embed(self, model, texts, deadline=None):
        self._unavailable()

    def generate(self, model, prompt, images=None, timeout=(2, 30), deadline=None):
        self._unavailable()

    def list_models(self):
        self._unavailable()

    def delete_model(self, model):
        self._unavailable()


class _CoreTransport:
    """Default transport: core's verified loopback Ollama paths."""

    def stream_chat(self, payload, cancel=None, deadline=None):
        import core
        return core.stream("/api/chat", payload, cancel=cancel,
                           deadline=600 if deadline is None else deadline)

    def capabilities(self, model, timeout=5):
        import core
        return core.model_capabilities(model, timeout=timeout)

    def list_models(self):
        import core
        return core.models()

    def delete_model(self, model):
        import core
        with core.local_request("DELETE", "/api/delete",
                                json={"model": model}, timeout=30):
            pass

    def chat_once(self, model, messages, tools=None, timeout=(2, 30),
                  options=None, deadline=None):
        import time
        import core
        if core.cloud_model(model) or core.embedding_model(model):
            raise core.LocalModelError(
                "Choose an installed local chat model.")
        if deadline is not None and deadline <= 0:
            raise TimeoutError("Ollama response timed out")
        started = time.monotonic()
        core.require_local_model(model, timeout=deadline)
        remaining = (None if deadline is None
                     else deadline - (time.monotonic() - started))
        if remaining is not None and remaining <= 0:
            raise TimeoutError("Ollama response timed out")
        payload = {"model": model, "messages": messages, "stream": False}
        if tools:
            payload["tools"] = tools
        if options:
            payload["options"] = options
        with core.local_request("POST", "/api/chat", json=payload,
                                timeout=timeout, deadline=remaining) as reply:
            return reply.json()

    def embed(self, model, texts, deadline=None):
        import time
        import core
        if deadline is not None and deadline <= 0:
            raise TimeoutError("Ollama response timed out")
        started = time.monotonic()
        core.require_local_model(model, timeout=deadline)
        remaining = (None if deadline is None
                     else deadline - (time.monotonic() - started))
        if remaining is not None and remaining <= 0:
            raise TimeoutError("Ollama response timed out")
        with core.local_request(
                "POST", "/api/embed",
                json={"model": model, "input": texts},
                timeout=(2, 15), deadline=remaining) as reply:
            return reply.json()["embeddings"]

    def generate(self, model, prompt, images=None, timeout=(2, 30),
                 deadline=None):
        import time
        import core
        if deadline is not None and deadline <= 0:
            raise TimeoutError("Ollama response timed out")
        started = time.monotonic()
        core.require_local_model(model, timeout=deadline)
        remaining = (None if deadline is None
                     else deadline - (time.monotonic() - started))
        if remaining is not None and remaining <= 0:
            raise TimeoutError("Ollama response timed out")
        payload = {"model": model, "stream": False, "format": "json",
                   "prompt": prompt, "options": {"temperature": 0}}
        if images:
            payload["images"] = images
        with core.local_request("POST", "/api/generate", json=payload,
                                timeout=timeout, deadline=remaining) as reply:
            return reply.json()["response"]


def _check_model(model):
    if not isinstance(model, str) or not model.strip():
        raise ModelUnavailable("No model selected; nothing was sent.")
    return model


class OllamaClient(ModelClient):
    provider = "ollama"
    enabled = True
    is_local = True

    def __init__(self, transport=None):
        self._transport = transport or _CoreTransport()

    def chat_once(self, model, messages, tools=None, timeout=(2, 30),
                  options=None, deadline=None):
        """One non-streaming chat; returns the assistant text only."""
        model = _check_model(model)
        if not isinstance(messages, list) or not messages:
            raise ModelUnavailable("No messages; nothing was sent.")
        data = self._transport.chat_once(
            model, messages, tools=tools, timeout=timeout, options=options,
            deadline=deadline)
        message = data.get("message") if isinstance(data, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise ModelUnavailable("Invalid model response.")
        return content

    def stream_chat(self, payload, cancel=None, deadline=None):
        if not isinstance(payload, dict):
            raise ModelUnavailable("Invalid request; nothing was sent.")
        _check_model(payload.get("model"))
        return self._transport.stream_chat(payload, cancel=cancel,
                                           deadline=deadline)

    def capabilities(self, model, timeout=5):
        return self._transport.capabilities(_check_model(model),
                                            timeout=timeout)

    def embed(self, model, texts, deadline=None):
        model = _check_model(model)
        if not isinstance(texts, list) or not texts \
                or not all(isinstance(text, str) for text in texts):
            raise ModelUnavailable("Invalid embedding input.")
        result = self._transport.embed(model, texts, deadline=deadline)
        if not isinstance(result, list) or len(result) != len(texts):
            raise ModelUnavailable("Invalid embedding response.")
        return result

    def generate(self, model, prompt, images=None, timeout=(2, 30),
                 deadline=None):
        return self._transport.generate(
            _check_model(model), prompt, images=images, timeout=timeout,
            deadline=deadline)

    def list_models(self):
        return self._transport.list_models()

    def delete_model(self, model):
        return self._transport.delete_model(_check_model(model))


class OpenAICompatibleClient(ModelClient):
    """Reserved interface only. Not implemented, never sends data."""

    provider = "openai-compatible"
    enabled = False
    is_local = False


def select_client(provider="ollama", transport=None):
    """Return the client for a provider name; unknown names fail closed.

    Selecting the reserved provider returns its disabled stub rather
    than silently falling back, so a future settings choice can never
    reroute local data without an explicit, implemented opt-in.
    """
    if provider == "ollama":
        return OllamaClient(transport=transport)
    if provider == "openai-compatible":
        return OpenAICompatibleClient()
    raise ModelUnavailable(f"Unknown model provider: {provider!r}")
