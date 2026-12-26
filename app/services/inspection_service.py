"""Coordinate safe fetch, extraction, persistence, and outline ranking."""

import hashlib
import json
import re

from rank_bm25 import BM25Plus

from app.config import get_settings
from app.models.page import PageRecord
from app.models.warning import WarningRecord
from app.repositories.page_repository import PageRepository
from app.repositories.slice_repository import SliceRepository
from app.schemas.inspect import InspectResponse, SliceOutline
from app.services.extraction_service import ExtractionService
from app.services.fetch_service import FetchService
from app.services.slicing_service import SlicingService
from app.utils.token_estimator import estimate_tokens
from app.utils.url_utils import canonicalize_url


EXTRACTOR_VERSION = "flame-document-5"


def _tokens(text: str) -> list[str]:
    normalized = re.sub(r"\bfy(?=(?:19|20)\d{2}\b)", "", text.casefold())
    return re.findall(r"\w+", normalized)


def _outline_title(record, terms: set[str]) -> str:
    """Give anonymous tables a matching row label without changing stored data."""
    if getattr(record, "kind", None) != "table" or not re.fullmatch(r"Table \d+(?: \(part \d+/\d+\))?", record.title):
        return record.title
    best, label = 0, ""
    for row in record.content.splitlines():
        cell = next((part.strip() for part in re.split(r"(?<!\\)\|", row) if part.strip()), "")
        overlap = len(terms.intersection(_tokens(cell)))
        if overlap > best:
            best, label = overlap, cell.replace(r"\|", "|")
    return f"{record.title} — {label[:100]}" if label else record.title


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
        document = self.extractor.extract(fetched.body, canonical_url, fetched.content_type)
        # A document's canonical link can intentionally point at a different
        # version path. Keep persistence and /open tied to the URL we fetched.
        document.canonical_url = canonical_url
        # Identical bytes can mean different text under different charsets.
        # Keep pre-upgrade slices addressable when extraction rules change.
        version = hashlib.sha256()
        version.update(f"{EXTRACTOR_VERSION}\0{fetched.content_type}\0".encode())
        version.update(fetched.body)
        content_hash = version.hexdigest()
        page_slices = self.slicer.build_slices(0, content_hash, document)
        settings = get_settings()
        ranked_records = self._rank_records(page_slices, query)
        selected_records = ranked_records[:settings.max_inspect_slices]
        was_truncated = len(ranked_records) > len(selected_records)
        if was_truncated:
            document.warnings.append(("partial", f"Only the top {settings.max_inspect_slices} relevant slices were retained."))
        page = PageRecord(
            canonical_url=canonical_url,
            original_url=url,
            title=document.title,
            fetched_at=fetched.fetched_at,
            content_hash=content_hash,
            extractor_version=EXTRACTOR_VERSION,
            published_date=document.published_date,
            modified_date=document.modified_date,
            http_status=fetched.status_code,
            content_type=fetched.content_type,
            status="success" if not document.warnings else "partial",
        )
        page = self.pages.save_page(page)
        if page.id is None:
            raise RuntimeError("Page repository did not return a persisted page ID.")
        for record in selected_records:
            record.page_id = page.id
        saved_records = self.slices.save_slices(page.id, selected_records)
        saved_by_id = {record.slice_id: record for record in saved_records}
        slice_records = [saved_by_id[record.slice_id] for record in selected_records if record.slice_id in saved_by_id]

        warnings = [WarningRecord(page_id=page.id, code=code, detail=detail[:300]) for code, detail in document.warnings]
        if warnings:
            self.pages.save_warnings(page.id, warnings)

        # Preserve relevance order through serialization and byte-budget trimming.
        terms = set(_tokens(query))
        outline = [
            SliceOutline(slice_id=s.slice_id, kind=s.kind, title=_outline_title(s, terms),
                         tokens=s.token_estimate or estimate_tokens(s.content))
            for s in slice_records
        ]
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

    @staticmethod
    def _rank_records(records, query: str):
        if not records:
            return []
        if not query.strip():
            return sorted(records, key=lambda item: item.ordinal)
        query_tokens = _tokens(query)
        terms = set(query_tokens)
        # Score the same descriptive row label that the caller sees in the outline.
        corpus = [_tokens(f"{_outline_title(item, terms)} {item.content}") or [""] for item in records]
        try:
            scores = BM25Plus(corpus, delta=0).get_scores(query_tokens)
            # A query inside a continuous script may have no word boundaries.
            # Preserve ordinary BM25 ordering when it already found matches.
            if query_tokens and not scores.any():
                phrase = query.strip().casefold()
                return sorted(records, key=lambda item: (phrase not in item.content.casefold(), item.ordinal))

            def weighted(score: float, item) -> float:
                raw = float(score)
                if raw <= 0:
                    return raw
                token_count = getattr(item, "token_estimate", 0)
                length_factor = 0.4 + 0.6 * min(1.0, token_count / 20.0)
                return raw * length_factor

            return [
                item
                for _, item in sorted(
                    zip(scores, records),
                    key=lambda pair: (-weighted(pair[0], pair[1]), pair[1].ordinal),
                )
            ]
        except (ValueError, ZeroDivisionError):
            return sorted(records, key=lambda item: item.ordinal)
