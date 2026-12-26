from app.providers.search.base import RawSearchResult


class SuppliedSearchURLProvider:
    """Adapter for benchmark-supplied source.search_url endpoints (Owner: Member 1)."""

    def __init__(self, search_url: str, timeout_seconds: float = 15.0) -> None:
        self.search_url = search_url
        self.timeout_seconds = timeout_seconds

    async def search(self, query: str, role: str | None = None) -> list[RawSearchResult]:
        raise NotImplementedError("SuppliedSearchURLProvider.search is not implemented yet.")
