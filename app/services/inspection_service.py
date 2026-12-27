"""Inspection v2: acquire, extract, rank, budget, then publish durable slice IDs."""
import asyncio
import hashlib
from time import perf_counter
from app.benchmark_trace import record
from app.services.benchmark_account import scoped, remember

from app.config import get_settings
from app.exceptions import AppError
from app.models.page import PageRecord
from app.models.slice import SliceRecord
from app.models.warning import WarningRecord
from app.repositories.page_repository import PageRepository
from app.repositories.slice_repository import SliceRepository
from app.schemas.common import MAX_INSPECT_RESPONSE_BYTES, WarningOut
from app.schemas.inspect import InspectResponse, SliceOutline
from app.services.extraction_service import ExtractionService
from app.services.fetch_service import FetchService, FetchedPage
from app.services.hybrid import rerank
from app.services.ranking_service import needs_semantic_ranking
from app.services.ranking_service import RankingService, outline_title as _outline_title, tokens
from app.services.slicing_service import SlicingService
from app.services.table_evidence import comparison_tables, align_periods
from app.services.section_evidence import section_views
from app.utils.url_utils import canonicalize_url

EXTRACTOR_VERSION = "flame-inspect-v2.4"


def _plan(records: list[SliceRecord], query: str, warnings: list[WarningOut]) -> InspectResponse:
    """Measure encoded entries once, reserving room for warnings before trimming."""
    limit = get_settings().max_inspect_slices
    terms = set(tokens(query))
    entries = [
        SliceOutline(slice_id=s.slice_id, kind=s.kind, title=_outline_title(s, terms),
                     tokens=s.token_estimate)
        for s in records[:limit]
    ]
    sizes = [len(item.model_dump_json().encode()) for item in entries]
    remaining = sum(sizes) + max(0, len(entries) - 1)
    envelope = InspectResponse(outline=[], warnings=warnings)
    if len(records) > limit or remaining + len(envelope.model_dump_json().encode()) > MAX_INSPECT_RESPONSE_BYTES:
        envelope.warnings.append(WarningOut(code="partial", detail="Outline limited to the highest ranked slices."))
        budget = MAX_INSPECT_RESPONSE_BYTES - len(envelope.model_dump_json().encode())
        while entries and remaining > budget:
            entries.pop()
            remaining -= sizes.pop() + bool(entries)
    return InspectResponse(outline=entries, warnings=envelope.warnings)


class InspectionService:
    def __init__(self) -> None:
        self.fetcher = FetchService()
        self.extractor = ExtractionService()
        self.slicer = SlicingService()
        self.pages = PageRepository()
        self.slices = SliceRepository()

    @staticmethod
    def _rank_records(records, query):
        return RankingService.rank_slices(query, records)

    async def inspect_page(self, url: str, query: str, account=None) -> InspectResponse:
        start = perf_counter()
        account = account if scoped(url, account) else None
        try:
            async with asyncio.timeout(get_settings().http_timeout_seconds):
                source = await self.fetcher.fetch(url, account) if account else await self.fetcher.fetch(url)
        except TimeoutError:
            return InspectResponse(
                outline=[],
                warnings=[WarningOut(code="other", detail="upstream_timeout: Document fetch exceeded the time limit.")],
            )
        except AppError as exc:
            if "not an allowed public HTTP(S) destination" in exc.message:
                raise
            if exc.status_code in {401, 403}:
                return InspectResponse(
                    outline=[],
                    warnings=[WarningOut(code="other", detail="access_forbidden_bot_or_paywall: Upstream returned HTTP 401/403.")],
                )
            if exc.status_code >= 500:
                return InspectResponse(
                    outline=[],
                    warnings=[WarningOut(code="other", detail=f"upstream_server_error: {exc.message}")],
                )
            raise
        record(fetch_ms=round(1000 * (perf_counter() - start)), document_bytes=len(source.body))
        # Parsing, scoring and SQLite writes must not block concurrent /find or /open calls.
        return await asyncio.to_thread(self._process, source, url, query, account)

    def _process(self, source: FetchedPage, requested: str, query: str, account=None) -> InspectResponse:
        url = canonicalize_url(source.final_url)
        start = perf_counter()
        doc = self.extractor.extract(source.body, url, source.content_type)
        doc.canonical_url = url
        version = hashlib.sha256(f"{EXTRACTOR_VERSION}\0{source.content_type}\0".encode())
        version.update(source.body)
        digest = version.hexdigest()
        for table in doc.raw_tables:
            table["content"] = align_periods(table["content"])
        doc.raw_tables.extend(comparison_tables(doc.raw_tables, query))
        doc.raw_sections.extend(section_views(doc.raw_sections, query))
        records = self.slicer.build_slices(0, digest, doc)
        ranked = self._rank_records(records, query)
        record(extract_rank_ms=round(1000*(perf_counter()-start)), candidate_slices=len(records),
               tables=len(doc.raw_tables), semantic="skipped")
        start = perf_counter()
        mode = get_settings().ranking_mode
        if (not account and needs_semantic_ranking(mode, query, ranked)
                and hasattr(self.slices, "db_path")):
            ranked = rerank(query, ranked, self.slices.db_path, adaptive=mode == "adaptive")
        record(rerank_ms=round(1000*(perf_counter()-start)))
        warnings = [WarningOut(code=code, detail=detail[:300]) for code, detail in doc.warnings]
        response = _plan(ranked, query, warnings)
        page = PageRecord(
            canonical_url=url, original_url=requested, title=doc.title, fetched_at=source.fetched_at,
            content_hash=digest, extractor_version=EXTRACTOR_VERSION, published_date=doc.published_date,
            modified_date=doc.modified_date, http_status=source.status_code, content_type=source.content_type,
            status="partial" if response.warnings else "success",
        )
        selected = ranked[:len(response.outline)]
        if account:
            remember(requested, account, page, selected, response.warnings)
        else:
            self._publish(page, selected, response.warnings)
        return response

    def _publish(self, page: PageRecord, records: list[SliceRecord], warnings: list[WarningOut]) -> None:
        page_id = self.pages.save_page(page).id
        if page_id is None:
            raise AppError("internal", "Document storage failed.", 500)
        for record in records:
            record.page_id = page_id
        saved = self.slices.save_slices(page_id, records)
        if {s.slice_id for s in saved} != {s.slice_id for s in records}:
            raise AppError("internal", "Incomplete slice storage.", 500)
        if warnings:
            self.pages.save_warnings(page_id, [
                WarningRecord(page_id=page_id, code=w.code, detail=w.detail) for w in warnings
            ])
