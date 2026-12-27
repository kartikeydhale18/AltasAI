"""Controlled near misses using the real /find service and fixed provider ordering."""
import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from app.providers.search.base import RawSearchResult
from app.providers.search.tavily import TavilySearchProvider
from app.services.search_service import SearchService


def search(query, rows):
    with patch.object(TavilySearchProvider, "search", AsyncMock(return_value=rows)):
        return asyncio.run(SearchService().find_sources(query))


@pytest.mark.parametrize("query,wrong,right", [
    ("Python 3.11 asyncio timeout", "Python 3.12 asyncio timeout (11 examples)",
     "Python 3.11 asyncio timeout"),
    ("Kubernetes v1.29 upgrade", "Kubernetes v1.30 upgrade from v1.29",
     "Kubernetes v1.29 upgrade guide"),
    ("C++ vector capacity", "C vector capacity", "C++ vector capacity"),
    ("C# string formatting", "C string formatting", "C# string formatting"),
    ("Node.js 20.1 migration", "Node.js 20.10 migration (1 minute)",
     "Node.js 20.1 migration"),
    ("Cloudflare Workers pricing", "Cloudflare Workers for Platforms pricing",
     "Cloudflare Workers pricing"),
    ("Redis eviction policy", "Redis eviction policy " * 12, "Redis eviction policy reference"),
    ("Docker compose profiles", "Docker compose profiles", "Docker compose profiles reference"),
])
def test_precise_match(query, wrong, right):
    rows = [
        RawSearchResult("https://docs.example/a", wrong,
                        "legacy archive, deprecated" if query.startswith("Docker") else ""),
        RawSearchResult("https://docs.example/b", right),
    ]
    assert search(query, rows)[0].url.endswith("/b")


def test_tracking_noise_and_clean_representative():
    base = "https://aws.amazon.com/s3/pricing"
    rows = [RawSearchResult(base + suffix, "AWS S3 pricing") for suffix in
            ("?loc=ft&source=post_page-----123", "?loc=3&pg=pr", "?utm_source=email", "")]
    assert [r.url for r in search("AWS S3 pricing", rows)] == [base]


def test_distinct_app_routes_and_versions():
    rows = [RawSearchResult("https://example.org/" + suffix, "Widget settings")
            for suffix in ("#/security", "#/billing", "?version=1", "?version=2")]
    assert len(search("Widget settings", rows)) == 4


def test_diversity_without_promoting_spam():
    rows = [RawSearchResult(f"https://one.example/{n}", "Storage quotas") for n in range(8)]
    rows += [RawSearchResult("https://spam.example/ad", "Storage quotas sponsored"),
             RawSearchResult("https://two.example/guide", "Storage quotas")]
    results = search("Storage quotas", rows)
    assert any("two.example" in r.url for r in results[:4])
    assert all("spam.example" not in r.url for r in results[:5])
    assert len(results) == 10


def test_keep_historical_sources_when_requested():
    rows = [RawSearchResult("https://example.org/current", "Widget API"),
            RawSearchResult("https://example.org/legacy", "Legacy Widget API")]
    assert search("legacy Widget API", rows)[0].url.endswith("/legacy")


def test_two_product_comparison():
    rows = [
        RawSearchResult("https://workers.cloudflare.com/pricing", "Pricing"),
        RawSearchResult("https://blog.example/vs", "Cloudflare Workers pricing vs other platforms"),
        RawSearchResult("https://developers.cloudflare.com/workers-for-platforms/pricing",
                        "Cloudflare Workers for Platforms pricing"),
    ]
    urls = [r.url for r in search("Cloudflare Workers pricing vs Workers for Platforms", rows)]
    assert all("cloudflare.com" in u for u in urls[:2])


def test_regional_pricing_is_distinct_but_not_default():
    rows = [RawSearchResult(f"https://aws.amazon.com/{prefix}s3/pricing", "S3 Pricing")
            for prefix in ("tw/", "")]
    results = search("AWS S3 pricing", rows)
    assert len(results) == 2 and results[0].url == "https://aws.amazon.com/s3/pricing"
    assert "/tw/" in search("AWS S3 pricing TW", rows)[0].url


def test_location_is_meaningful_outside_vendor_tracking():
    rows = [RawSearchResult(f"https://store.example/pricing?loc={city}", "Storage pricing")
            for city in ("Berlin", "Paris")]
    assert len(search("Storage pricing", rows)) == 2


def test_supplied_cpp_results_keep_distinct_operations():
    base = "https://en.cppreference.com/w/cpp/"
    rows = [
        RawSearchResult("https://example.org/blog", "C++ vector capacity vs reverse"),
        RawSearchResult(base + "container/vector/capacity.html", "std::vector::capacity"),
        RawSearchResult(base + "algorithm/reverse.html", "std::reverse"),
        RawSearchResult(base + "container/list/reverse.html", "std::list::reverse"),
    ]
    results = search("C++ vector capacity vs reverse", rows)
    assert {r.url for r in results[:2]} == {rows[1].url, rows[2].url}


def test_aws_pricing_discovery_preserves_qualifiers():
    from app.services.search_discovery import discovery_query

    for product in ("Lambda", "S3"):
        query = f"AWS {product} pricing"
        assert "English site:aws.amazon.com" in discovery_query(query, None)
        for qualifier in ("TW", "in German", "vs Azure", "台湾"):
            assert "English site:" not in discovery_query(f"{query} {qualifier}", None)


def test_aws_pricing_tracking_links_do_not_crowd_out_regional_options():
    base = "https://aws.amazon.com/lambda/pricing"
    rows = [RawSearchResult(base + suffix, "AWS Lambda Pricing")
            for suffix in ("?sc_channel=ps", "?icmpid=docs_console_unmapped", "?region=us")]
    results = search("AWS Lambda pricing", rows)
    assert len(results) == 2
    assert any("region=us" in r.url for r in results)


def test_direct_answer_beats_high_trust_topic_only_match():
    overview = RawSearchResult("https://docs.python.org/3/", "Python documentation")
    answer = RawSearchResult("https://example.org/guides/asyncio",
                             "Python asyncio task cancellation tutorial")
    query = "Python asyncio task cancellation tutorial"
    for rows in ([overview, answer], [answer, overview]):
        results = search(query, rows)
        assert results[0].url == answer.url
        assert results[1].trust > results[0].trust


def test_documentation_request_prefers_matching_publisher_reference():
    reference = RawSearchResult("https://docs.python.org/3.11/library/asyncio-task.html",
                                "Coroutines and Tasks — Python 3.11 documentation",
                                "asyncio timeout_at")
    tutorial = RawSearchResult("https://example.org/tutorial",
                               "Python 3.11 asyncio timeout_at documentation")
    for rows in ([tutorial, reference], [reference, tutorial]):
        assert search("Python 3.11 asyncio timeout_at documentation", rows)[0].url == reference.url
