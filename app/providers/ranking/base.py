from typing import Protocol, Sequence

from app.models.slice import SliceRecord


class SliceRanker(Protocol):
    def rank(self, query: str, slices: Sequence[SliceRecord]) -> list[SliceRecord]:
        """Return slices ordered from most relevant to least relevant."""
        ...
