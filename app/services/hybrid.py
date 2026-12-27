"""Optional semantic reranking adapted from feat/hybrid (cedf953)."""
import hashlib
import logging
from app.benchmark_trace import record
from functools import lru_cache
from threading import Lock

import numpy as np

from app.database.db import get_db

MODEL = "BAAI/bge-small-en-v1.5"
_lock = Lock()
_log = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _load():
    try:
        from fastembed import TextEmbedding
        return TextEmbedding(model_name=MODEL, threads=4)
    except Exception:
        _log.exception("Hybrid model unavailable. Using Inspect V2 ranking until restart.")
        return None


def _scores(model, query, items, db_path, *, adaptive=False):
    texts = [f"{item.title}\n{item.content}" for item in items]
    keys = [hashlib.sha256(f"{MODEL}\0{text}".encode()).hexdigest() for text in texts]
    vectors = {}
    with get_db(db_path) as db:
        for i in range(0, len(keys), 500):
            batch = keys[i:i + 500]
            slots = ",".join("?" for _ in batch)
            for key, blob in db.execute(
                f"SELECT digest, vector FROM slice_embeddings WHERE digest IN ({slots})", batch
            ):
                if len(blob) == 384 * 4:
                    vectors[key] = np.frombuffer(blob, dtype="<f4")

    missing = {k: t for k, t in zip(keys, texts) if k not in vectors}
    # BGE returns unit vectors. Never persist the query.
    # FastEmbed sorts by token length and restores input order. Small batches
    # avoid padding short passages to the longest candidate on CPU.
    inputs = [query, *missing.values()]
    if adaptive and len(inputs) > 2:
        embeddings = model.embed(inputs, batch_size=2)
    else:
        embeddings = model.embed(inputs)
    encoded = np.asarray(list(embeddings), dtype="<f4")
    if encoded.shape != (1 + len(missing), 384) or not np.isfinite(encoded).all():
        raise ValueError("Invalid embedding batch")
    if missing:
        vectors.update(zip(missing, encoded[1:]))
        with get_db(db_path) as db:
            db.executemany("INSERT OR REPLACE INTO slice_embeddings VALUES (?, ?)",
                           [(key, vectors[key].tobytes()) for key in missing])
    return np.stack([vectors[key] for key in keys]) @ encoded[0]


def rerank(query, ranked, db_path, *, adaptive=False):
    """Fuse semantic rank with Inspect V2, which already boosts numeric tables."""
    try:
        if not _lock.acquire(timeout=0.3 if adaptive else -1):
            record(semantic="busy")
            return ranked
        try:
            model = _load()
            if model is None:
                record(semantic="unavailable")
                return ranked
            candidates = ranked[:16]
            scores = _scores(model, query, candidates, db_path, adaptive=adaptive)
            record(semantic="used")
        finally:
            _lock.release()
        semantic = sorted(range(len(candidates)), key=lambda i: -scores[i])
        positions = {i: rank for rank, i in enumerate(semantic, 1)}

        def fused(i):
            return 1.35 / (61 + i) + 0.85 / (60 + positions[i])

        order = sorted(semantic, key=fused, reverse=True)
        first = ranked[0]
        if (getattr(first, "kind", None) == "table"
                or query.casefold().strip() in first.title.casefold()):
            order.remove(0)
            order.insert(0, 0)
        return [ranked[i] for i in order] + ranked[len(candidates):]
    except Exception:
        record(semantic="failed")
        _log.exception("Semantic ranking failed. Keeping Inspect V2 order.")
        return ranked
