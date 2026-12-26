from dataclasses import dataclass
from typing import Protocol


@dataclass(slots=True)
class RawSearchResult:
    """Provider-agnostic search result before scoring and normalization."""

    url: str
    title: str = ""
    snippet: str = ""
    date: str | None = None
    source_name: str = ""
    raw_score: float | None = None
    batch_rank: int | None = None


class SearchProvider(Protocol):
    async def search(self, query: str, role: str | None = None) -> list[RawSearchResult]:
        """Return candidate search results for a query."""
        ...
