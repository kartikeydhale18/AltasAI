import re
from typing import Sequence

import numpy as np
from rank_bm25 import BM25Okapi

from app.models.slice import SliceRecord

_TOKEN_RE = re.compile(r"[a-z0-9_]+(?:\.[a-z0-9_]+)*")
_NUMERIC_INTENT_TERMS = frozenset({
    "table", "price", "pricing", "cost", "costs", "seat", "seats",
    "limit", "limits", "rate", "rates", "asset", "assets", "revenue",
    "total", "balance", "year", "schedule", "fee", "fees", "plan",
    "plans", "quota", "quotas", "row", "rows", "column", "million",
    "billion", "how", "many", "much",
})


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


class BM25SliceRanker:
    """Lexical BM25 slice ranker with title, phrase, and numeric-table weighting."""

    def rank(self, query: str, slices: Sequence[SliceRecord]) -> list[SliceRecord]:
        items = list(slices)
        if not items:
            return []
        cleaned_query = " ".join(query.lower().split())
        if not cleaned_query:
            return sorted(items, key=lambda s: s.ordinal)

        query_tokens = _tokenize(cleaned_query)
        if not query_tokens:
            return sorted(items, key=lambda s: s.ordinal)

        corpus = [_tokenize(f"{s.title} {s.content}") or [""] for s in items]
        try:
            scores = BM25Okapi(corpus).get_scores(query_tokens)
        except (ValueError, ZeroDivisionError):
            return sorted(items, key=lambda s: s.ordinal)

        query_set = set(query_tokens)
        numeric_intent = bool(query_set & _NUMERIC_INTENT_TERMS)

        def combined_score(raw_score: float, item: SliceRecord) -> float:
            content_tokens = set(_tokenize(item.content))
            slice_tokens = set(_tokenize(item.title)) | content_tokens
            coverage = len(query_set & slice_tokens) / len(query_set)
            content_coverage = len(query_set & content_tokens) / len(query_set)
            # Blend overall + body-specific lexical coverage so slices with actual
            # answer content beat title-only stubs even on small 2-4 slice pages.
            base = max(0.0, float(raw_score)) + 0.35 * coverage + 0.35 * content_coverage
            if base <= 0:
                return base
            token_count = item.token_estimate
            length_factor = 0.25 + 0.75 * min(1.0, token_count / 60.0)
            table_boost = 1.25 if (numeric_intent and item.kind == "table") else 1.0
            if numeric_intent:
                has_digits = bool(re.search(r"\d", item.content))
                numeric_boost = 1.20 if has_digits else 0.75
            else:
                numeric_boost = 1.0

            title_tokens = set(_tokenize(item.title))
            title_overlap = len(query_set & title_tokens) / len(query_set)
            title_boost = 1.0 + 0.25 * title_overlap

            phrase_boost = 1.0
            if len(query_tokens) >= 2:
                haystack = f"{item.title} {item.content}".lower()
                if cleaned_query in haystack:
                    phrase_boost = 1.25

            return base * length_factor * table_boost * numeric_boost * title_boost * phrase_boost

        return [
            item
            for _, item in sorted(
                zip(scores, items),
                key=lambda pair: (-combined_score(pair[0], pair[1]), pair[1].ordinal),
            )
        ]

    def rank_hybrid(
        self,
        query: str,
        slices: Sequence[SliceRecord],
        q_vec: np.ndarray | None,
        k: int = 60,
    ) -> list[SliceRecord]:
        """Rank slices using BM25 + FastEmbed cosine similarity via Reciprocal Rank Fusion."""
        items = list(slices)
        if not items:
            return []
        bm25_ranked = self.rank(query, items)
        if q_vec is None or q_vec.size == 0:
            return bm25_ranked

        doc_vecs: list[np.ndarray] = []
        for item in items:
            if not item.embedding:
                return bm25_ranked
            vec = np.frombuffer(item.embedding, dtype=np.float32)
            if vec.shape[0] != q_vec.shape[0]:
                return bm25_ranked
            doc_vecs.append(vec)

        matrix = np.vstack(doc_vecs)
        sem_scores = (matrix @ q_vec).tolist()

        bm25_rank = {item.slice_id: rank + 1 for rank, item in enumerate(bm25_ranked)}
        sem_order = sorted(range(len(items)), key=lambda i: sem_scores[i], reverse=True)
        sem_rank = {items[idx].slice_id: rank + 1 for rank, idx in enumerate(sem_order)}
        numeric_intent = bool(set(_tokenize(query)) & _NUMERIC_INTENT_TERMS)

        def rrf_score(item: SliceRecord) -> float:
            length_factor = 0.25 + 0.75 * min(1.0, item.token_estimate / 60.0)
            table_boost = 1.25 if (numeric_intent and item.kind == "table") else 1.0
            base_rrf = (1.35 / (k + bm25_rank[item.slice_id])) + (0.85 / (k + sem_rank[item.slice_id]))
            return base_rrf * length_factor * table_boost

        return sorted(items, key=lambda item: (-rrf_score(item), item.ordinal))
