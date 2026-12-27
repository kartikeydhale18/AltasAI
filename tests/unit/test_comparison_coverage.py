import asyncio

from app.providers.search.base import RawSearchResult
from app.services.search_service import SearchService


def test_comparison_keeps_both_subjects_near_top(monkeypatch):
    service = SearchService()

    async def search(*args, **kwargs):
        return [
            RawSearchResult("https://prism.example/one", "Prism pricing", "Prism pricing rates"),
            RawSearchResult("https://prism.example/two", "Prism pricing details", "Prism pricing rates"),
            RawSearchResult("https://halo.example/pricing", "Halo pricing", "Halo pricing rates"),
        ]

    monkeypatch.setattr(service, "_search_with_fallback", search)
    results = asyncio.run(service.find_sources("Compare Prism and Halo pricing"))
    assert any("prism.example" in r.url for r in results[:2])
    assert any("halo.example" in r.url for r in results[:2])
