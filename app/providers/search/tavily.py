from app.providers.search.base import RawSearchResult


class TavilySearchProvider:
    """Tavily search API adapter (Owner: Member 1)."""

    def __init__(self, api_key: str, timeout_seconds: float = 15.0) -> None:
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds

    async def search(self, query: str, role: str | None = None) -> list[RawSearchResult]:
        raise NotImplementedError("TavilySearchProvider.search is not implemented yet.")
