from app.schemas.find import FindResult, FreshnessFilter, SearchSource


class SearchService:
    """Orchestrates provider selection, normalization, and scoring for /find (Owner: Member 1)."""

    async def find_sources(
        self,
        query: str,
        role: str | None = None,
        freshness: FreshnessFilter | None = None,
        source: SearchSource | None = None,
    ) -> list[FindResult]:
        raise NotImplementedError("SearchService.find_sources is not implemented yet.")
