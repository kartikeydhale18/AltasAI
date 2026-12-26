from typing import Sequence

from app.models.slice import SliceRecord


class RankingService:
    """Selects the configured SliceRanker (BM25 in MVP) and orders slices (Owner: Member 1)."""

    def rank_slices(self, query: str, slices: Sequence[SliceRecord]) -> list[SliceRecord]:
        raise NotImplementedError("RankingService.rank_slices is not implemented yet.")
