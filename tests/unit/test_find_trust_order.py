import asyncio

from app.providers.search.base import RawSearchResult
from app.services.search_service import SearchService


def test_find_orders_by_displayed_trust_before_relevance(monkeypatch):
    rows = [
        RawSearchResult("https://example.org/blog/widget-api", "Widget API", "Widget API guide"),
        RawSearchResult("https://example.net/article", "Widget API", "Widget API written by Jane. References."),
        RawSearchResult("https://example.com/article", "Widget API", "Widget examples"),
    ]

    async def search(_self, query, role=None):
        return rows

    monkeypatch.setattr("app.services.search_service.TavilySearchProvider.search", search)
    results = asyncio.run(SearchService().find_sources("Widget API"))
    assert len(results) == 3
    assert [r.trust for r in results] == sorted((r.trust for r in results), reverse=True)
    assert results[0].url == "https://example.net/article"
