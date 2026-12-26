from app.models.slice import SliceRecord


class SliceRepository:
    """SQLite persistence for extracted content slices (Owner: Member 3)."""

    def save_slices(self, page_id: int, slices: list[SliceRecord]) -> list[SliceRecord]:
        raise NotImplementedError("SliceRepository.save_slices is not implemented yet.")

    def list_by_page(self, page_id: int) -> list[SliceRecord]:
        raise NotImplementedError("SliceRepository.list_by_page is not implemented yet.")

    def get_by_url_and_slice_id(self, canonical_url: str, slice_id: str) -> SliceRecord | None:
        raise NotImplementedError("SliceRepository.get_by_url_and_slice_id is not implemented yet.")
