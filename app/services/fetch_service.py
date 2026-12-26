from dataclasses import dataclass


@dataclass(slots=True)
class FetchedPage:
    final_url: str
    status_code: int
    content_type: str
    body: bytes
    fetched_at: str


class FetchService:
    """Fetches public HTTP(S) webpages safely with HTTPX (Owner: Member 2)."""

    async def fetch(self, url: str) -> FetchedPage:
        raise NotImplementedError("FetchService.fetch is not implemented yet.")
