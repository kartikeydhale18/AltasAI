from app.models.page import PageRecord
from app.models.warning import WarningRecord


class PageRepository:
    """SQLite persistence for pages and page warnings (Owner: Member 3)."""

    def get_latest_by_url(self, canonical_url: str) -> PageRecord | None:
        raise NotImplementedError("PageRepository.get_latest_by_url is not implemented yet.")

    def save_page(self, page: PageRecord, warnings: list[WarningRecord] | None = None) -> PageRecord:
        raise NotImplementedError("PageRepository.save_page is not implemented yet.")

    def get_warnings(self, page_id: int, slice_id: str | None = None) -> list[WarningRecord]:
        raise NotImplementedError("PageRepository.get_warnings is not implemented yet.")
