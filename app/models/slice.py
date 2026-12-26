from dataclasses import dataclass

from app.schemas.common import SliceKind


@dataclass(slots=True)
class SliceRecord:
    page_id: int
    slice_id: str
    kind: SliceKind
    title: str
    content: str
    token_estimate: int
    content_hash: str
    created_at: str
    structural_path: str | None = None
    ordinal: int = 0
    id: int | None = None
    embedding: bytes | None = None
