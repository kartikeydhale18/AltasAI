import asyncio

import httpx
import pytest

from app.config import get_settings
from app.providers.search.base import RawSearchResult
from app.services.search_service import SearchService


def test_rate_limit_cooldown_uses_fallback(monkeypatch):
    from app.api.error_handlers import AppError

    calls = []

    class Limited:
        async def search(self, *args):
            calls.append("primary")
            raise AppError("internal", "Rate limited", 502, retry_after=60)

    async def fallback(self, query, role=None, *args):
        calls.append("fallback")
        return [RawSearchResult("https://en.wikipedia.org/wiki/Example", "Example")]

    monkeypatch.setattr(SearchService, "_wiki_search", fallback)
    service = SearchService()

    async def run():
        for _ in range(2):
            assert await service._search_with_fallback(
                Limited(), "Example birth date", None, get_settings())

    asyncio.run(run())
    assert calls == ["primary", "fallback", "fallback"]


class Primary:
    def __init__(self, status):
        self.status = status
        self.calls = 0

    async def search(self, query, role=None):
        self.calls += 1
        response = httpx.Response(self.status, request=httpx.Request("POST", "https://example.org"))
        response.raise_for_status()


def test_exhausted_quota_uses_fallback_without_repeating_primary(monkeypatch):
    calls = []
    monkeypatch.setattr(get_settings(), "wikipedia_min_interval_seconds", 0)

    async def fallback(self, query, role=None):
        calls.append(query)
        return [RawSearchResult("https://en.wikipedia.org/wiki/Example", "Example")]

    monkeypatch.setattr("app.providers.search.wikipedia.WikipediaSearchProvider.search", fallback)
    service = SearchService()
    primary = Primary(432)

    async def run():
        first = await service._search_with_fallback(primary, "Example", None, get_settings())
        second = await service._search_with_fallback(primary, "Another", None, get_settings())
        assert first and second

    asyncio.run(run())
    assert primary.calls == 1
    assert calls == ["Example", "Another"]


def test_nonquota_error_is_not_hidden():
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(SearchService()._search_with_fallback(Primary(401), "Example", None, get_settings()))


def test_fallback_can_be_disabled(monkeypatch):
    monkeypatch.setattr(get_settings(), "wikipedia_fallback_enabled", False)
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(SearchService()._search_with_fallback(Primary(432), "Example", None, get_settings()))


def test_reference_queries_preserve_subject_and_statistical_topic():
    from app.providers.search.wikipedia import reference_query
    assert reference_query("Ada Lovelace birth date") == "Ada Lovelace"
    assert reference_query("Earth population 2020") == "Earth population"
    assert reference_query("Python programming language release history") == "Python programming language"


@pytest.fixture
def wiki(monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "wikipedia_fallback_enabled", True)
    monkeypatch.setattr(cfg, "wikipedia_min_interval_seconds", 0)
    queue = []

    async def handle(self, request):
        assert request.url.host == "en.wikipedia.org"
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return queue


def article():
    return httpx.Response(200, json={"query": {"search": [
        None, {"title": 2, "pageid": 1}, {"title": "Example", "pageid": 12},
    ]}})


@pytest.mark.parametrize("failure", [httpx.Response(503), httpx.ReadTimeout("timeout")])
def test_one_retry_on_transient_fallback_error(wiki, failure):
    wiki.extend([failure, article()])
    rows = asyncio.run(SearchService()._search_with_fallback(Primary(433), "Example", None, get_settings()))
    assert [row.title for row in rows] == ["Example"]
    assert not wiki


@pytest.mark.parametrize("status", [429, 503])
def test_wikipedia_backoff_shared_across_queries(wiki, status):
    from app.exceptions import AppError

    wiki.extend([httpx.Response(status, headers={"Retry-After": "60"}), article()])
    service = SearchService()
    primary = Primary(432)

    async def run():
        for query in ("Example", "Another"):
            with pytest.raises(AppError) as error:
                await service._search_with_fallback(primary, query, None, get_settings())
            assert 59 <= error.value.retry_after <= 60

    asyncio.run(run())
    assert primary.calls == 1 and len(wiki) == 1


def test_invalid_fallback_is_not_a_successful_empty_search(wiki):
    wiki.append(httpx.Response(200, json={"error": {"code": "invalid"}}))
    with pytest.raises(ValueError):
        asyncio.run(SearchService()._search_with_fallback(Primary(432), "Example", None, get_settings()))


def test_concurrent_fallback_is_paced(monkeypatch, wiki):
    from time import monotonic

    monkeypatch.setattr(get_settings(), "wikipedia_min_interval_seconds", 0.05)
    starts = []

    async def record(self, query, role=None):
        starts.append(monotonic())
        return []

    monkeypatch.setattr("app.providers.search.wikipedia.WikipediaSearchProvider.search", record)
    service = SearchService()
    primary = Primary(432)

    async def run():
        await asyncio.gather(*(service._search_with_fallback(primary, q, None, get_settings())
                               for q in ("A", "B", "C")))

    asyncio.run(run())
    assert len(starts) == 3
    assert all(b - a >= 0.045 for a, b in zip(starts, starts[1:]))


def test_transient_primary_fallback_only_for_reference_queries(wiki):
    service = SearchService()
    primary = Primary(503)
    wiki.append(article())

    async def run():
        assert await service._search_with_fallback(primary, "Example birth date", None, get_settings())
        with pytest.raises(httpx.HTTPStatusError):
            await service._search_with_fallback(primary, "Widgets", None, get_settings())

    asyncio.run(run())
    assert primary.calls == 2 and not wiki


def test_equivalent_subjects_share_public_rows_but_not_account_requests(wiki, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "cache_enabled", True)
    monkeypatch.setattr(cfg, "cache_ttl_seconds", 60)
    service = SearchService()
    primary = Primary(432)
    wiki.extend([article(), article()])

    async def run():
        results = await asyncio.gather(*(
            service._search_with_fallback(primary, query, None, cfg)
            for query in ("Example birth date", "Example death date")
        ))
        assert results[0] == results[1] and len(wiki) == 1
        await service._search_with_fallback(primary, "Example birth date", None, cfg, False)
        assert not wiki

    asyncio.run(run())


def test_subject_cache_expiry_and_capacity(wiki, monkeypatch):
    cfg = get_settings()
    monkeypatch.setattr(cfg, "cache_enabled", True)
    monkeypatch.setattr(cfg, "cache_ttl_seconds", 15)
    monkeypatch.setattr(cfg, "find_cache_capacity", 1)
    now = 1
    monkeypatch.setattr("app.services.search_service.monotonic", lambda: now)
    service = SearchService()
    primary = Primary(432)
    wiki.extend(article() for _ in range(4))

    async def run():
        nonlocal now
        for q in ("Example", "Example", "Another", "Example"):
            await service._search_with_fallback(primary, q, None, cfg)
        assert len(wiki) == 1
        now += 16
        await service._search_with_fallback(primary, "Example", None, cfg)
        assert not wiki

    asyncio.run(run())
