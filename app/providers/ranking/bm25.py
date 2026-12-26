from typing import Sequence

from app.models.slice import SliceRecord


class BM25SliceRanker:
    """Lexical BM25 slice ranker implementation (Owner: Member 1)."""

    def rank(self, query: str, slices: Sequence[SliceRecord]) -> list[SliceRecord]:
        raise NotImplementedError("BM25SliceRanker.rank is not implemented yet.")
