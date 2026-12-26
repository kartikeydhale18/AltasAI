"""Coordinate safe fetch, extraction, persistence, and outline ranking."""

from dataclasses import dataclass
import json

from rank_bm25 import BM25Okapi

from app.config import get_settings
from app.models.page import PageRecord
from app.models.warning import WarningRecord
from app.repositories.page_repository import PageRepository
from app.repositories.slice_repository import SliceRepository
from app.schemas.inspect import InspectResponse, SliceOutline
from app.services.extraction_service import ExtractionService
from app.services.fetch_service import FetchService
from app.services.slicing_service import SlicingService
from app.utils.hashing import sha256_hex
from app.utils.token_estimator import estimate_tokens
from app.utils.url_utils import canonicalize_url


@dataclass(slots=True)
class _Candidate:
    slice_id: str
    kind: str
    title: str
    content: str
    tokens: int
    ordinal: int


def _tokens(text: str) -> list[str]:
    return text.lower().split()


class InspectionService:
    """Fetch a page and return a ranked outline whose IDs are persisted."""

    def __init__(self) -> None:
        self.fetcher = FetchService()
        self.extractor = ExtractionService()
        self.slicer = SlicingService()
        self.pages = PageRepository()
        self.slices = SliceRepository()

    async def inspect_page(self, url: str, query: str) -> InspectResponse:
        fetched = await self.fetcher.fetch(url)
        canonical_url = canonicalize_url(fetched.final_url)
        html = fetched.body.decode("utf-8", errors="replace")
        document = self.extractor.extract(html, canonical_url)
        canonical_url = canonicalize_url(document.canonical_url)
        content_hash = sha256_hex(fetched.body.decode("utf-8", errors="replace"))
        page = PageRecord(
            canonical_url=canonical_url,
            original_url=url,
            title=document.title,
            fetched_at=fetched.fetched_at,
            content_hash=content_hash,
            extractor_version="flame-html-1",
            published_date=document.published_date,
            modified_date=document.modified_date,
            http_status=fetched.status_code,
            content_type=fetched.content_type,
            status="success" if not document.warnings else "partial",
        )
        page = self.pages.save_page(page)
        if page.id is None:
            raise RuntimeError("Page repository did not return a persisted page ID.")
        slice_records = self.slicer.build_slices(page.id, content_hash, document)
        settings = get_settings()
        slice_records = slice_records[:settings.max_inspect_slices]
        slice_records = self.slices.save_slices(page.id, slice_records)

        warnings = [WarningRecord(page_id=page.id, code=code, detail=detail[:300]) for code, detail in document.warnings]
        if warnings:
            self.pages.save_warnings(page.id, warnings)

        candidates = [
            _Candidate(s.slice_id, s.kind, s.title, s.content, s.token_estimate or estimate_tokens(s.content), s.ordinal)
            for s in slice_records
        ]
        if candidates and query.strip():
            corpus = [_tokens(f"{item.title} {item.content}") or [""] for item in candidates]
            try:
                scores = BM25Okapi(corpus).get_scores(_tokens(query))
                def _weighted(score: float, item: _Candidate) -> float:
                    raw = float(score)
                    if raw <= 0:
                        return raw
                    # Gently dampen ultra-short stub slices so substantive sections aren't drowned out.
                    length_factor = 0.4 + 0.6 * min(1.0, item.tokens / 20.0)
                    return raw * length_factor
                candidates = [
                    candidate
                    for _, candidate in sorted(
                        zip(scores, candidates),
                        key=lambda pair: (-_weighted(pair[0], pair[1]), pair[1].ordinal),
                    )
                ]
            except (ValueError, ZeroDivisionError):
                candidates.sort(key=lambda item: item.ordinal)
        else:
            candidates.sort(key=lambda item: item.ordinal)
        outline = [SliceOutline(slice_id=item.slice_id, kind=item.kind, title=item.title, tokens=item.tokens) for item in candidates]
        public_warnings = [{"code": warning.code, "detail": warning.detail} for warning in warnings]
        # Keep within the contract byte budget, trimming only complete outline entries.
        while True:
            response = InspectResponse(outline=outline, warnings=public_warnings)
            size = len(json.dumps(response.model_dump(), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            if size <= 65_536 or not outline:
                return response
            outline.pop()
            if not public_warnings:
                public_warnings = [{"code": "partial", "detail": "Outline was shortened to fit the response size limit."}]
