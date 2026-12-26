from app.schemas.open import OpenResponse


class RetrievalService:
    """Retrieves exact persisted slices for /open without re-fetching (Owner: Member 3)."""

    async def open_slice(self, url: str, slice_id: str) -> OpenResponse:
        raise NotImplementedError("RetrievalService.open_slice is not implemented yet.")
