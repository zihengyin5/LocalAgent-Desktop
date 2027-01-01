"""Real generation metrics. No Qt, network, or model dependencies.

Only measured values are reported: Ollama's own eval counters from the
final stream event when present, otherwise local monotonic timing plus
the actual output length, labelled as such.  A metric that cannot be
measured is None and is never rendered as a guess.
"""


def _count(event, key):
    value = event.get(key)
    if type(value) is int and value >= 0:
        return value
    return None


class GenerationMetrics:
    """One chat request: first-token latency, output size and speed."""

    def __init__(self, started):
        self.started = started
        self.first_token_at = None
        self.ended_at = None
        self.chars = 0
        self.eval_count = None
        self.eval_duration_ns = None
        self.prompt_eval_count = None

    def note_text(self, text, now):
        if not text:
            return
        if self.first_token_at is None:
            self.first_token_at = now
        self.chars += len(text)

    def note_event(self, event):
        """Capture Ollama's counters from the final (done) event only."""
        if not isinstance(event, dict) or event.get("done") is not True:
            return
        self.eval_count = _count(event, "eval_count")
        duration = _count(event, "eval_duration")
        self.eval_duration_ns = duration if duration else None
        self.prompt_eval_count = _count(event, "prompt_eval_count")

    def finish(self, now):
        if self.ended_at is None:
            self.ended_at = now

    def snapshot(self, now):
        """Measured values only; missing ones stay None.

        speed is ("tok", value) from Ollama's eval counters, or
        ("char", value) from local timing over the actual output
        length.  context_tokens is prompt+generated tokens actually
        processed; the model's capacity is not known here (no num_ctx
        is sent), so no occupancy percentage is invented.
        """
        end = self.ended_at if self.ended_at is not None else now
        ttft = None
        if self.first_token_at is not None:
            ttft = max(0.0, self.first_token_at - self.started)
        speed = None
        if self.eval_count and self.eval_duration_ns:
            speed = ("tok", self.eval_count / (self.eval_duration_ns / 1e9))
        elif self.chars and self.first_token_at is not None and end > self.first_token_at:
            speed = ("char", self.chars / (end - self.first_token_at))
        context = None
        if self.prompt_eval_count is not None and self.eval_count is not None:
            context = self.prompt_eval_count + self.eval_count
        return {
            "ttft_s": ttft,
            "chars": self.chars,
            "tokens": self.eval_count,
            "speed": speed,
            "context_tokens": context,
        }


def format_metrics(snapshot, words):
    """Small one-line summary; absent metrics are omitted, not faked.

    words templates carry a {value} placeholder: metric_ttft,
    metric_speed_tok, metric_speed_char, metric_tokens, metric_chars,
    metric_context.
    """
    parts = []
    if snapshot.get("ttft_s") is not None:
        parts.append(words["metric_ttft"].format(value=snapshot["ttft_s"]))
    speed = snapshot.get("speed")
    if speed:
        kind, value = speed
        parts.append(words["metric_speed_" + kind].format(value=value))
    if snapshot.get("tokens") is not None:
        parts.append(words["metric_tokens"].format(value=snapshot["tokens"]))
    elif snapshot.get("chars"):
        parts.append(words["metric_chars"].format(value=snapshot["chars"]))
    if snapshot.get("context_tokens") is not None:
        parts.append(
            words["metric_context"].format(value=snapshot["context_tokens"]))
    return " · ".join(parts)
