from datetime import datetime, timezone

from app.config import get_settings
from app.models.page import PageRecord
from app.repositories.page_repository import PageRepository


def _parse_fetched_at(value: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class CacheService:
    """Manages SQLite page-cache TTL and freshness checks."""

    def __init__(
        self,
        page_repository: PageRepository | None = None,
        ttl_seconds: int | None = None,
        enabled: bool | None = None,
    ) -> None:
        settings = get_settings()
        self.page_repository = page_repository or PageRepository()
        self.ttl_seconds = settings.cache_ttl_seconds if ttl_seconds is None else ttl_seconds
        self.enabled = settings.cache_enabled if enabled is None else enabled

    def is_fresh(self, page: PageRecord) -> bool:
        if not self.enabled or self.ttl_seconds <= 0:
            return False
        if page.status != "success":
            return False
        fetched_dt = _parse_fetched_at(page.fetched_at)
        if fetched_dt is None:
            return False
        age_seconds = (datetime.now(timezone.utc) - fetched_dt).total_seconds()
        return 0 <= age_seconds <= self.ttl_seconds

    def get_reusable_page(self, canonical_url: str) -> PageRecord | None:
        if not self.enabled or self.ttl_seconds <= 0:
            return None
        if not hasattr(self.page_repository, "get_latest_by_url"):
            return None
        page = self.page_repository.get_latest_by_url(canonical_url)
        if page is None or not self.is_fresh(page):
            return None
        return page
