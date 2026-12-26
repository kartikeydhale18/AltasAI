from app.models.page import PageRecord


class CacheService:
    """Manages SQLite page-cache TTL and freshness checks (Owner: Member 3)."""

    def get_reusable_page(self, canonical_url: str) -> PageRecord | None:
        raise NotImplementedError("CacheService.get_reusable_page is not implemented yet.")

    def is_fresh(self, page: PageRecord) -> bool:
        raise NotImplementedError("CacheService.is_fresh is not implemented yet.")
