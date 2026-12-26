from typing import Sequence

import numpy as np

from app.config import get_settings
from app.models.slice import SliceRecord
from app.providers.ranking.base import SliceRanker
from app.providers.ranking.bm25 import BM25SliceRanker


class RankingService:
    """Selects the configured SliceRanker and orders slices (BM25 + FastEmbed RRF)."""

    def __init__(self, ranker: SliceRanker | None = None) -> None:
        if ranker is not None:
            self.ranker = ranker
        else:
            _ = get_settings().ranking_mode
            self.ranker = BM25SliceRanker()

    def rank_slices(
        self,
        query: str,
        slices: Sequence[SliceRecord],
        q_vec: np.ndarray | None = None,
    ) -> list[SliceRecord]:
        if q_vec is not None and isinstance(self.ranker, BM25SliceRanker):
            return self.ranker.rank_hybrid(query, slices, q_vec)
        return self.ranker.rank(query, slices)
