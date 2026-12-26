from dataclasses import dataclass
from typing import Literal

PageStatus = Literal["success", "partial", "blocked", "failed"]


@dataclass(slots=True)
class PageRecord:
    canonical_url: str
    original_url: str
    title: str
    fetched_at: str
    content_hash: str
    extractor_version: str
    published_date: str | None = None
    modified_date: str | None = None
    http_status: int | None = None
    content_type: str | None = None
    status: PageStatus = "success"
    id: int | None = None
