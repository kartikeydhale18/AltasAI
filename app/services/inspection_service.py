"""Coordinate safe fetch, extraction, persistence, caching, and outline ranking."""

from dataclasses import dataclass
import json

from app.config import get_settings
from app.embedder import embed_texts, is_embedder_ready
from app.exceptions import AppError
from app.models.page import PageRecord
from app.models.slice import SliceRecord
from app.models.warning import WarningRecord
from app.repositories.page_repository import PageRepository
from app.repositories.slice_repository import SliceRepository
from app.repositories.snippet_repository import SnippetRepository
from app.schemas.common import AccountInfo, MAX_INSPECT_RESPONSE_BYTES, MAX_INSPECT_SLICES
from app.schemas.inspect import InspectResponse, SliceOutline
from app.services.cache_service import CacheService
from app.services.extraction_service import ExtractionService
from app.services.fetch_service import FetchService
from app.services.ranking_service import RankingService
from app.services.slicing_service import SlicingService
from app.utils.hashing import make_slice_id, sha256_hex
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


def _build_outline_response(
    slice_records: list,
    warnings: list[WarningRecord],
) -> InspectResponse:
    candidates = [
        _Candidate(
            s.slice_id,
            s.kind,
            s.title,
            s.content,
            s.token_estimate or estimate_tokens(s.content),
            s.ordinal,
        )
        for s in slice_records
    ]
    outline = [
        SliceOutline(slice_id=item.slice_id, kind=item.kind, title=item.title, tokens=item.tokens)
        for item in candidates[:MAX_INSPECT_SLICES]
    ]
    public_warnings = [{"code": warning.code, "detail": warning.detail} for warning in warnings]
    # Keep within the contract byte budget, trimming only complete outline entries.
    while True:
        response = InspectResponse(outline=outline, warnings=public_warnings)
        size = len(
            json.dumps(
                response.model_dump(),
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        if size <= MAX_INSPECT_RESPONSE_BYTES or not outline:
            return response
        outline.pop()
        if not public_warnings:
            public_warnings = [
                {
                    "code": "partial",
                    "detail": "Outline was shortened to fit the response size limit.",
                }
            ]


class InspectionService:
    """Fetch (or reuse cached) a page and return a ranked outline whose IDs are persisted."""

    def __init__(self) -> None:
        self.fetcher = FetchService()
        self.extractor = ExtractionService()
        self.slicer = SlicingService()
        self.pages = PageRepository()
        self.slices = SliceRepository()
        self.snippets = SnippetRepository()
        self.ranker = RankingService()

    async def _try_cache_hit(self, url: str, query: str) -> InspectResponse | None:
        if not (
            hasattr(self.pages, "get_latest_by_url")
            and hasattr(self.slices, "list_by_page")
            and hasattr(self.pages, "get_warnings")
        ):
            return None
        try:
            lookup_url = canonicalize_url(url)
        except ValueError:
            return None
        if hasattr(self, "snippets"):
            aliased = self.snippets.resolve_alias(lookup_url)
            if aliased:
                lookup_url = aliased
        cache = CacheService(page_repository=self.pages)
        cached_page = cache.get_reusable_page(lookup_url)
        if cached_page is None or cached_page.id is None:
            return None
        cached_slices = self.slices.list_by_page(cached_page.id)
        if not cached_slices:
            return None
        q_vec = None
        if is_embedder_ready() and all(s.embedding for s in cached_slices):
            vecs = await embed_texts([query])
            if vecs.shape[0] == 1:
                q_vec = vecs[0]
        ranked_slices = self.ranker.rank_slices(query, cached_slices, q_vec=q_vec)
        settings = get_settings()
        ranked_slices = ranked_slices[:settings.max_inspect_slices]
        warnings = self.pages.get_warnings(cached_page.id)
        return _build_outline_response(ranked_slices, warnings)

    def _save_fallback_snippet(
        self,
        url: str,
        req_canonical: str,
        title: str,
        snippet: str,
        published_date: str | None,
        reason_detail: str,
    ) -> InspectResponse:
        content_hash = sha256_hex(snippet)
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc).isoformat()
        page = PageRecord(
            canonical_url=req_canonical,
            original_url=url,
            title=title or "Search Snippet Fallback",
            fetched_at=now,
            content_hash=content_hash,
            extractor_version="flame-fallback-1",
            published_date=published_date,
            modified_date=None,
            http_status=200,
            content_type="text/plain",
            status="partial",
        )
        page = self.pages.save_page(page)
        if page.id is None:
            return InspectResponse(outline=[], warnings=[{"code": "other", "detail": reason_detail}])
        slice_id = make_slice_id(req_canonical, content_hash, "section", "fallback:0", 0)
        fallback_slice = SliceRecord(
            page_id=page.id,
            slice_id=slice_id,
            kind="section",
            title=title or "Search Snippet Fallback",
            content=snippet,
            token_estimate=estimate_tokens(snippet),
            content_hash=content_hash,
            created_at=now,
            structural_path="fallback:0",
            ordinal=0,
        )
        saved = self.slices.save_slices(page.id, [fallback_slice])
        warning = WarningRecord(page_id=page.id, code="other", detail=reason_detail[:300])
        self.pages.save_warnings(page.id, [warning])
        return _build_outline_response(saved, [warning])

    async def inspect_page(
        self,
        url: str,
        query: str,
        account: AccountInfo | None = None,
    ) -> InspectResponse:
        snippets_repo = SnippetRepository()
        try:
            req_canonical = canonicalize_url(url)
        except ValueError:
            req_canonical = url

        try:
            if account is None:
                cached = await self._try_cache_hit(url, query)
                if cached is not None:
                    return cached
                fetched = await self.fetcher.fetch(url)
            else:
                fetched = await self.fetcher.fetch(url, account=account)
        except AppError as exc:
            if "not an allowed public HTTP(S) destination" in exc.message:
                raise
            if exc.status_code in {401, 403}:
                detail = "access_forbidden_bot_or_paywall: The upstream page returned HTTP 401/403."
                cached_snip = snippets_repo.get_snippet(req_canonical) if account is None else None
                if cached_snip:
                    return self._save_fallback_snippet(
                        url, req_canonical, cached_snip[0], cached_snip[1], cached_snip[2], detail
                    )
                return InspectResponse(outline=[], warnings=[{"code": "other", "detail": detail}])
            if exc.status_code >= 500:
                detail = f"upstream_server_error: {exc.message}"
                cached_snip = snippets_repo.get_snippet(req_canonical) if account is None else None
                if cached_snip:
                    return self._save_fallback_snippet(
                        url, req_canonical, cached_snip[0], cached_snip[1], cached_snip[2], detail
                    )
                return InspectResponse(outline=[], warnings=[{"code": "other", "detail": detail}])
            raise

        canonical_url = canonicalize_url(fetched.final_url)
        if req_canonical != canonical_url:
            snippets_repo.save_alias(req_canonical, canonical_url)
        document = self.extractor.extract(fetched.body, canonical_url, fetched.content_type)
        if getattr(fetched, "truncated", False):
            document.warnings.append(("partial", "Page download was capped at 1.5 MB."))
        # A document's canonical link can intentionally point at a different
        # version path. Keep persistence and /open tied to the URL we fetched.
        document.canonical_url = canonical_url
        content_hash = sha256_hex(fetched.body.decode("utf-8", errors="replace"))
        page_slices = self.slicer.build_slices(0, content_hash, document)
        settings = get_settings()
        q_vec = None
        if is_embedder_ready() and page_slices:
            texts = [f"{s.title}\n{s.content[:500]}" for s in page_slices] + [query]
            vecs = await embed_texts(texts)
            if vecs.shape[0] == len(texts):
                for s, vec in zip(page_slices, vecs[:-1]):
                    s.embedding = vec.tobytes()
                q_vec = vecs[-1]
        ranked_records = self.ranker.rank_slices(query, page_slices, q_vec=q_vec)
        selected_records = ranked_records[:settings.max_inspect_slices]
        was_truncated = len(ranked_records) > len(selected_records)
        if was_truncated:
            document.warnings.append(
                ("partial", f"Only the top {settings.max_inspect_slices} relevant slices were retained.")
            )
        is_partial = any(code in {"partial", "login_required"} for code, _ in document.warnings)
        page = PageRecord(
            canonical_url=canonical_url,
            original_url=url,
            title=document.title,
            fetched_at=fetched.fetched_at,
            content_hash=content_hash,
            extractor_version="flame-document-2",
            published_date=document.published_date,
            modified_date=document.modified_date,
            http_status=fetched.status_code,
            content_type=fetched.content_type,
            status="partial" if is_partial else "success",
        )
        page = self.pages.save_page(page)
        if page.id is None:
            raise RuntimeError("Page repository did not return a persisted page ID.")
        for record in selected_records:
            record.page_id = page.id
        saved_records = self.slices.save_slices(page.id, selected_records)
        saved_by_id = {record.slice_id: record for record in saved_records}
        slice_records = [
            saved_by_id[record.slice_id]
            for record in selected_records
            if record.slice_id in saved_by_id
        ]

        warnings = [
            WarningRecord(page_id=page.id, code=code, detail=detail[:300])
            for code, detail in document.warnings
        ]
        if warnings:
            self.pages.save_warnings(page.id, warnings)

        return _build_outline_response(slice_records, warnings)
