import asyncio
from concurrent.futures import ThreadPoolExecutor

from app.api.error_handlers import AppError
from app.repositories.page_repository import PageRepository
from app.repositories.slice_repository import SliceRepository
from app.schemas.common import MAX_OPEN_RESPONSE_BYTES, WarningOut, validate_iso_date
from app.schemas.open import OpenResponse
from app.utils.url_utils import canonicalize_url

_TRUNCATION_WARNING = WarningOut(
    code="partial",
    detail="Slice content was truncated to fit the 256 KiB response limit.",
)
_OPEN_WORKERS = ThreadPoolExecutor(max_workers=8, thread_name_prefix="slice-read")
_SUPERSEDED_PAGE_WARNING = WarningOut(
    code="outdated",
    detail="A newer version of this page has been indexed.",
)


def _safe_iso_date(published_date: str | None, modified_date: str | None) -> str | None:
    """Return a validated YYYY-MM-DD date from page metadata, never fetch time."""
    for candidate in (published_date, modified_date):
        if candidate is None:
            continue
        try:
            return validate_iso_date(candidate)
        except ValueError:
            continue
    return None


def _fit_response_budget(
    response: OpenResponse,
    max_bytes: int = MAX_OPEN_RESPONSE_BYTES,
) -> OpenResponse:
    """Ensure the serialized JSON response stays within the 256 KiB /open limit."""
    encoded = response.model_dump_json().encode("utf-8")
    if len(encoded) <= max_bytes:
        return response

    warnings = list(response.warnings)
    if not any(w.code == "partial" and "truncated" in w.detail.lower() for w in warnings):
        warnings.append(_TRUNCATION_WARNING)

    # Start with an upper bound on how many UTF-8 bytes content can occupy.
    empty_response = OpenResponse(
        slice_id=response.slice_id,
        kind=response.kind,
        content="",
        date=response.date,
        warnings=warnings,
    )
    overhead = len(empty_response.model_dump_json().encode("utf-8"))
    remaining_bytes = max(0, max_bytes - overhead)

    # Binary search on character count because JSON escaping can expand characters.
    content = response.content
    low, high = 0, len(content)
    best = ""
    while low <= high:
        mid = (low + high) // 2
        candidate = OpenResponse(
            slice_id=response.slice_id,
            kind=response.kind,
            content=content[:mid],
            date=response.date,
            warnings=warnings,
        )
        size = len(candidate.model_dump_json().encode("utf-8"))
        if size <= max_bytes:
            best = content[:mid]
            low = mid + 1
        else:
            high = mid - 1

    # Guarantee safety even if remaining_bytes is tiny.
    if not best and remaining_bytes == 0:
        return empty_response

    return OpenResponse(
        slice_id=response.slice_id,
        kind=response.kind,
        content=best,
        date=response.date,
        warnings=warnings,
    )


class RetrievalService:
    """Retrieves exact persisted slices for /open without re-fetching (Owner: Member 3)."""

    def __init__(
        self,
        slice_repository: SliceRepository | None = None,
        page_repository: PageRepository | None = None,
    ) -> None:
        self.slice_repository = slice_repository or SliceRepository()
        self.page_repository = page_repository or PageRepository()

    async def open_slice(self, url: str, slice_id: str) -> OpenResponse:
        """Run synchronous SQLite reads without blocking the request loop."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(_OPEN_WORKERS, self._open_slice, url, slice_id)

    def _open_slice(self, url: str, slice_id: str) -> OpenResponse:
        try:
            canonical_url = canonicalize_url(url)
        except ValueError as exc:
            raise AppError(code="unsupported", message=str(exc), status_code=400) from exc

        found = self.slice_repository.get_slice_with_page(
            canonical_url, slice_id, original_url=url
        )
        if found is None:
            raise AppError(
                code="not_found",
                message="The requested page or slice was not found.",
                status_code=404,
            )

        slice_record, page_record = found
        page_warnings = (
            self.page_repository.get_warnings(page_record.id, slice_id=slice_id)
            if page_record.id is not None
            else []
        )
        warnings = [
            WarningOut(code=w.code, detail=w.detail[:300])
            for w in page_warnings
        ]

        latest_page = self.page_repository.get_latest_by_url(page_record.canonical_url)
        if (
            latest_page is not None
            and page_record.id is not None
            and latest_page.id != page_record.id
            and _SUPERSEDED_PAGE_WARNING not in warnings
        ):
            warnings.append(_SUPERSEDED_PAGE_WARNING)

        response = OpenResponse(
            slice_id=slice_id,
            kind=slice_record.kind,
            content=slice_record.content,
            date=_safe_iso_date(page_record.published_date, page_record.modified_date),
            warnings=warnings,
        )
        return _fit_response_budget(response)
