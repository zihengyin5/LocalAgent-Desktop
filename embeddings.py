"""Local derived vector cache. Only explicit UI actions can pull a model."""
import hashlib
import math
from collections import Counter

from storage import JsonFile, valid_text

MODEL = "nomic-embed-text"
LIMITS = {"memory": 500, "chunk": 2000}
BATCH = 32


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def vector(values):
    if (not isinstance(values, list) or not 1 <= len(values) <= 4096
            or not all(type(x) in (float, int) and abs(x) <= 1e6 for x in values)):
        raise ValueError("Invalid embedding")
    rounded = [round(x, 4) for x in values]
    if not any(rounded):
        raise ValueError("Zero embedding")
    return rounded


def valid_cache(rows):
    if not isinstance(rows, list) or len(rows) > sum(LIMITS.values()):
        return False
    seen = set()
    counts = Counter()
    for row in rows:
        if not isinstance(row, dict):
            return False
        kind = row.get("kind")
        if (kind not in LIMITS or not valid_text(row.get("id"), 1200)
                or not valid_text(row.get("text_hash"), 64)
                or not valid_text(row.get("model"), 128)
                or row.get("dim") != len(vector(row.get("vector")))
                or (kind, row["id"]) in seen):
            return False
        seen.add((kind, row["id"]))
        counts[kind] += 1
    return all(counts[k] <= LIMITS[k] for k in counts)


def local_model(name):
    import core
    with core.local_request("GET", "/api/tags", timeout=(2, 4)) as response:
        for row in response.json()["models"]:
            if (row.get("name") in (name, name + ":latest")
                    and not row.get("remote_host") and not row.get("remote_model")):
                return
    raise ValueError("Local model unavailable")


def ollama_embed(texts):
    import core
    with core.local_request("POST", "/api/embed", json={"model": MODEL, "input": texts},
                            timeout=(2, 15)) as response:
        return response.json()["embeddings"]


def cosine(x, y):
    return sum(a*b for a, b in zip(x, y)) / (math.hypot(*x) * math.hypot(*y))


def lexical(wanted, docs):
    frequency = Counter(t for doc in docs for t in doc & wanted)
    return [sum((1 + math.log((len(docs)+1)/(1+frequency[t])))
                * (0.2 if len(t) == 1 else 1) for t in doc & wanted)
            / math.sqrt(max(1, len(doc))) for doc in docs]


class VectorIndex:
    def __init__(self, directory, embedder=None):
        self.file = JsonFile(directory / "embeddings.json", [], valid_cache)
        self.embed = embedder or ollama_embed
        self.mode = "TF-IDF"

    def prune(self, kind, texts):
        keep = [r for r in self.file.data if r["kind"] != kind or
                (r["id"] in texts and r["text_hash"] == digest(texts[r["id"]]))]
        if len(keep) != len(self.file.data):
            self.file.commit(keep)

    def rank(self, kind, query, texts, scores, cancelled=lambda: False):
        """Return the complete lexical ranking on any partial or invalid batch."""
        self.mode = "TF-IDF"
        if not texts or cancelled():
            return scores
        try:
            if self.file.error or len(texts) > LIMITS[kind]:
                return scores
            if self.embed is ollama_embed:
                local_model(MODEL)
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
            q, = self.embed([query])
            q = vector(q)
            for start in range(0, len(missing), BATCH):
                if cancelled():
                    return scores
                keys = missing[start:start+BATCH]
                batch = self.embed([texts[key] for key in keys])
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
                other = [r for r in self.file.data if r["kind"] != kind]
                self.file.commit(other + list(rows.values()))
            scale = max(1, max(scores))
            hybrid = [0.7 * cosine(q, rows[key]["vector"]) + 0.3 * score / scale
                      for key, score in zip(texts, scores, strict=True)]
            self.mode = "Hybrid"
            return hybrid
        except Exception:
            # A missing model, broken response or unwritable cache must never block chat.
            return scores
