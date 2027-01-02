"""Local derived vector cache. Only explicit UI actions can pull a model."""
import hashlib
import math
import threading
from collections import Counter
from functools import cached_property

from storage import JsonFile, valid_text

MODEL = "nomic-embed-text"
LIMITS = {"memory": 500, "chunk": 2000}
BATCH = 32
# Hybrid ranking: 70% vector cosine (floored) + 30% normalised
# TF-IDF keyword score. Knowledge search documents the same weights.
HYBRID_VECTOR_WEIGHT = 0.7
HYBRID_KEYWORD_WEIGHT = 0.3


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _check_vector(values):
    if (not isinstance(values, list) or not 1 <= len(values) <= 4096
            or not all(type(x) in (float, int) and abs(x) <= 1e6 for x in values)):
        raise ValueError("Invalid embedding")
    # Check the largest magnitude once instead of rounding a whole cached row.
    if not round(max(map(abs, values)), 4):
        raise ValueError("Zero embedding")
    return len(values)


def vector(values):
    _check_vector(values)
    return [round(x, 4) for x in values]


def valid_cache(rows):
    if not isinstance(rows, list) or len(rows) > sum(LIMITS.values()):
        return False
    seen = set()
    counts = Counter()
    for row in rows:
        if not isinstance(row, dict):
            return False
        kind = row.get("kind")
        if (not isinstance(kind, str) or kind not in LIMITS or not valid_text(row.get("id"), 1200)
                or not valid_text(row.get("text_hash"), 64)
                or not valid_text(row.get("model"), 128)
                or type(row.get("dim")) is not int or row["dim"] != _check_vector(row.get("vector"))
                or (kind, row["id"]) in seen):
            return False
        seen.add((kind, row["id"]))
        counts[kind] += 1
    return all(counts[k] <= LIMITS[k] for k in counts)


def local_model(name):
    import core
    core.require_local_model(name)


def ollama_embed(texts, deadline=None):
    from model_client import select_client
    return select_client().embed(MODEL, texts, deadline=deadline)


def cosine(x, y, norm=None):
    dot = math.sumprod(x, y) if hasattr(math, "sumprod") else sum(a*b for a, b in zip(x, y))
    return dot / ((norm or math.hypot(*x)) * math.hypot(*y))


def lexical(wanted, docs):
    # Keep only matching terms instead of retaining every token of 2,000 chunks.
    matches = [(len(doc), doc & wanted) for doc in docs]
    frequency = Counter(t for _, terms in matches for t in terms)
    weights = {t: (1 + math.log((len(matches)+1)/(1+count))) * (0.2 if len(t) == 1 else 1)
               for t, count in frequency.items()}
    return [sum(weights[t] for t in terms) / math.sqrt(max(1, size))
            for size, terms in matches]


class VectorIndex:
    def __init__(self, directory, embedder=None):
        self.path = directory / "embeddings.json"
        self.embed = embedder or ollama_embed
        self.mode = "TF-IDF"
        # Serialises cache commits: a worker-thread rank() must not
        # resurrect rows a UI-thread prune() (memory clear/delete)
        # just removed, and vice versa for the other kind's rows.
        self._lock = threading.Lock()

    @cached_property
    def file(self):
        # Most launches use lexical recall. Load derived data on first use/prune.
        return JsonFile(self.path, [], valid_cache)

    def prune(self, kind, texts, keep_prefixes=()):
        with self._lock:
            keep = [r for r in self.file.data if r["kind"] != kind or
                    r["id"].partition(":")[0] in keep_prefixes or
                    (r["id"] in texts and r["text_hash"] == digest(texts[r["id"]]))]
            if len(keep) != len(self.file.data):
                self.file.commit(keep)

    def _embed_bounded(self, texts, deadline_provider):
        """One embedding batch inside the remaining task budget."""
        if deadline_provider is None:
            return self.embed(texts)
        budget = deadline_provider()
        if budget is not None and budget <= 0:
            raise TimeoutError("task deadline exceeded")
        import inspect
        try:
            params = inspect.signature(self.embed).parameters
        except (TypeError, ValueError):
            params = {}
        if "deadline" in params or any(
                p.kind is inspect.Parameter.VAR_KEYWORD
                for p in params.values()):
            return self.embed(texts, deadline=budget)
        return self.embed(texts)

    def rank(self, kind, query, texts, scores, cancelled=lambda: False,
             deadline_provider=None):
        """Return the complete lexical ranking on any partial or invalid batch."""
        self.mode = "TF-IDF"
        if not texts or cancelled():
            return scores
        try:
            if self.file.error or len(texts) > LIMITS[kind]:
                return scores
            old = {r["id"]: r for r in self.file.data
                   if r["kind"] == kind and r["model"] == MODEL}
            rows, missing = {}, []
            for key, text in texts.items():
                if key in old and old[key]["text_hash"] == digest(text):
                    rows[key] = old[key]
                else:
                    missing.append(key)
            if cancelled():
                return scores
            q, = self._embed_bounded([query], deadline_provider)
            q = vector(q)
            for start in range(0, len(missing), BATCH):
                if cancelled():
                    return scores
                keys = missing[start:start+BATCH]
                batch = self._embed_bounded(
                    [texts[key] for key in keys], deadline_provider)
                for key, values in zip(keys, batch, strict=True):
                    values = vector(values)
                    rows[key] = dict(id=key, kind=kind, text_hash=digest(texts[key]),
                                     model=MODEL, dim=len(values), vector=values)
            if cancelled():
                return scores
            if any(row["dim"] != len(q) for row in rows.values()):
                self.prune(kind, {})
                return scores
            if rows != old:
                with self._lock:
                    # Re-check inside the lock: a clear/delete that
                    # landed while embedding must not be undone by
                    # this stale snapshot writing old rows back.
                    if cancelled():
                        return scores
                    other = [r for r in self.file.data if r["kind"] != kind]
                    self.file.commit(other + list(rows.values()))
            scale = max(1, max(scores))
            norm = math.hypot(*q)
            hybrid = []
            for key, score in zip(texts, scores, strict=True):
                if cancelled():
                    return scores
                # Unrelated texts still cosine around 0.1-0.2 with
                # nomic-embed-text; without a floor every memory/file chunk
                # scores > 0 and weak matches crowd out the context budget.
                semantic = max(0.0, cosine(q, rows[key]["vector"], norm) - 0.2) / 0.8
                hybrid.append(HYBRID_VECTOR_WEIGHT * semantic
                              + HYBRID_KEYWORD_WEIGHT * score / scale)
            self.mode = "Hybrid"
            return hybrid
        except Exception:
            # A missing model, broken response or unwritable cache must never block chat.
            return scores
