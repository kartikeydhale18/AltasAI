from dataclasses import dataclass

from app.schemas.common import WarningCode


@dataclass(slots=True)
class WarningRecord:
    page_id: int
    code: WarningCode
    detail: str
    slice_id: str | None = None
    id: int | None = None
