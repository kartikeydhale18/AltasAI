import asyncio

import httpx
import pytest

from app.config import get_settings
from app.providers.search.base import RawSearchResult
from app.services.search_service import SearchService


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
