import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.database.db import init_db
from app.models.page import PageRecord
from app.models.slice import SliceRecord
from app.repositories.page_repository import PageRepository
from app.repositories.slice_repository import SliceRepository
from app.schemas.common import AccountInfo
from app.services.cache_service import CacheService
from app.services.fetch_service import FetchedPage
from app.services.inspection_service import InspectionService
from app.services.ranking_service import RankingService


def test_ranking_service_prefers_matching_title_and_table_for_numeric_query() -> None:
    slices = [
        SliceRecord(
            page_id=1,
            slice_id="s_prose",
            kind="section",
            title="Overview",
            content="Our plans are designed for teams of all sizes. Check the pricing details below.",
            token_estimate=16,
            content_hash="h1",
            created_at="2026-12-26T00:00:00Z",
            ordinal=0,
        ),
        SliceRecord(
            page_id=1,
            slice_id="s_table",
            kind="table",
            title="Plan Seats and Pricing",
            content="| Plan | Seats |\n| --- | --- |\n| Free | 3 |\n| Team | 25 |",
            token_estimate=22,
            content_hash="h2",
            created_at="2026-12-26T00:00:00Z",
            ordinal=1,
        ),
    ]
    ranked = RankingService().rank_slices("How many seats on Free plan pricing", slices)
    assert ranked[0].slice_id == "s_table"


def test_cache_service_freshness_and_inspection_reuse(tmp_path: Path) -> None:
    db_path = tmp_path / "cache.db"
    init_db(db_path)
    page_repo = PageRepository(db_path=db_path)
    slice_repo = SliceRepository(db_path=db_path)

    now = datetime.now(timezone.utc)
    fresh_page = page_repo.save_page(
        PageRecord(
            canonical_url="https://example.com/cached",
            original_url="https://example.com/cached",
            title="Cached Doc",
            fetched_at=now.isoformat(),
            content_hash="h_fresh",
            extractor_version="1.0",
            status="success",
        )
    )
    assert fresh_page.id is not None
    slice_repo.save_slices(
        fresh_page.id,
        [
            SliceRecord(
                page_id=fresh_page.id,
                slice_id="s_1",
                kind="section",
                title="Rate Limits",
                content="The API allows 100 uploads per minute on standard plans.",
                token_estimate=12,
                content_hash="sh_1",
                created_at=now.isoformat(),
                ordinal=0,
            )
        ],
    )

    cache = CacheService(page_repository=page_repo, ttl_seconds=3600, enabled=True)
    assert cache.get_reusable_page("https://example.com/cached") is not None

    stale_page = PageRecord(
        canonical_url="https://example.com/stale",
        original_url="https://example.com/stale",
        title="Stale",
        fetched_at=(now - timedelta(hours=2)).isoformat(),
        content_hash="h_stale",
        extractor_version="1.0",
        status="success",
    )
    assert cache.is_fresh(stale_page) is False

    # InspectionService reuses cache when account is None without calling fetcher.fetch()
    fetch_calls = 0

    class CountingFetcher:
        async def fetch(self, url: str, account=None):
            nonlocal fetch_calls
            fetch_calls += 1
            return FetchedPage(
                url,
                200,
                "text/html",
                b"<html><body><h1>Rate Limits</h1><p>Updated: 200 uploads per minute for authenticated users.</p></body></html>",
                now.isoformat(),
            )

    service = InspectionService()
    service.pages = page_repo
    service.slices = slice_repo
    service.fetcher = CountingFetcher()

    resp_cached = asyncio.run(service.inspect_page("https://example.com/cached", "uploads minute"))
    assert fetch_calls == 0
    assert resp_cached.outline[0].slice_id == "s_1"

    # Authenticated inspect bypasses cache and fetches fresh content
    resp_auth = asyncio.run(
        service.inspect_page(
            "https://example.com/cached",
            "uploads minute",
            account=AccountInfo(cookie="sid=123"),
        )
    )
    assert fetch_calls == 1
    assert len(resp_auth.outline) == 1
