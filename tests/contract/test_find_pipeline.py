from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.schemas.inspect import InspectRequest

BASE = {"contract": "agent-search/1", "query": "widgets"}
SOURCE = {"search_url": "https://search.example/search?q=widgets"}
client = TestClient(app)


@pytest.fixture
def provider(monkeypatch):
    calls = []
    rows = []

    async def resolve(url):
        assert url.host == "search.example"
        return "93.184.216.34"

    async def send(self, request, **kwargs):
        calls.append(request)
        if rows and isinstance(rows[0], str):
            return httpx.Response(200, html=rows[0], request=request)
        return httpx.Response(200, json={"results": rows}, request=request)

    monkeypatch.setattr("app.providers.search.supplied_url.resolve", resolve)
    monkeypatch.setattr(httpx.AsyncClient, "send", send)
    return rows, calls


def find(**extra):
    response = client.post("/find", json={**BASE, "source": SOURCE, **extra})
    assert response.status_code == 200, response.text
    assert len(response.content) <= 65536
    return response.json()["results"]


def test_supplied_source_and_handoff(provider):
    rows, calls = provider
    today = datetime.now(timezone.utc).date().isoformat()
    rows.extend([
        dict(url="/old", title="Widgets", date="2000-01-01"),
        dict(url="/guide?utm_source=x", title="Widgets"),
        dict(url="/guide", title="Widgets", date=today),
        dict(url="/other", title="Widgets", date="unknown"),
        dict(url="javascript:void(0)", title="Widgets"),
        dict(url="/irrelevant", title="Cooking"),
    ])
    results = find(freshness={"max_age_days": 30}, account={"cookie": "private"})
    assert [r["date"] for r in results] == [today, None]
    assert results[0]["url"] == "https://search.example/guide"
    for item in results:
        InspectRequest(**BASE, url=item["url"])
    request, = calls
    assert request.url.raw_path == b"/search?q=widgets"
    assert request.headers["host"] == "search.example"
    assert "authorization" not in request.headers and "cookie" not in request.headers


def test_role_and_spam(provider):
    rows, _ = provider
    rows.extend([
        dict(url="https://promo.example", title="Widgets affiliate pricing"),
        dict(url="/billing", title="Widgets pricing"),
        dict(url="/iam", title="Widgets encryption"),
    ])
    finance = find(role="finance")
    assert finance[0]["url"].endswith("/billing")
    assert finance[-1]["trust"] < finance[0]["trust"]
    assert find(role="security")[0]["url"].endswith("/iam")


def test_html_source(provider):
    provider[0].append('<article><a href="/docs">Widgets manual</a></article>')
    assert find()[0]["url"] == "https://search.example/docs"


def test_default_provider(provider, monkeypatch):
    rows, calls = provider
    monkeypatch.setattr(get_settings(), "tavily_api_key", "test")
    rows.append(dict(url="https://example.org", content="Widgets"))
    assert find(source=None)[0]["date"] is None
    assert calls[0].url.host == "api.tavily.com"


def test_limits(provider):
    rows, _ = provider
    assert find() == []
    rows.extend(dict(url=f"/{i}", title="Widgets") for i in range(15))
    assert len(find()) == 10
    for row in rows:
        row["url"] += "界" * 4000
    assert 0 < len(find()) < 10


def test_block_local_source():
    response = client.post("/find", json={**BASE, "source": {"search_url": "http://127.0.0.1/"}})
    assert response.status_code == 403


def test_scoped_search_retries_empty_results(provider, monkeypatch):
    import json

    _, calls = provider
    monkeypatch.setattr(get_settings(), "tavily_api_key", "test")
    assert find(source=None, query="AWS S3", role="security") == []
    first, fallback = [json.loads(call.content) for call in calls]
    assert first["include_domains"] == ["aws.amazon.com"]
    assert "security" in first["query"]
    assert "include_domains" not in fallback


def test_tavily_date_filter(provider, monkeypatch):
    import json
    from datetime import timedelta

    rows, calls = provider
    rows.append(dict(url="https://example.org/widgets", title="Widgets"))
    monkeypatch.setattr(get_settings(), "tavily_api_key", "test")
    result = find(source=None, freshness={"max_age_days": 30})
    assert result[0]["date"] is None
    cutoff = datetime.now(timezone.utc).date() - timedelta(days=30)
    assert json.loads(calls[0].content)["start_date"] == cutoff.isoformat()


def test_dated_release_search(provider, monkeypatch):
    import json
    from email.utils import format_datetime

    rows, calls = provider
    monkeypatch.setattr(get_settings(), "tavily_api_key", "test")
    now = datetime.now(timezone.utc)
    rows.extend([
        dict(url="https://example.org/old", title="Widgets release",
             published_date="Mon, 01 Jan 2001 00:00:00 GMT"),
        dict(url="https://example.org/new", title="Widgets release",
             published_date=format_datetime(now, usegmt=True)),
    ])
    results = find(source=None, query="Widgets release", freshness={"max_age_days": 30})
    assert [r["date"] for r in results] == [now.date().isoformat()]
    assert json.loads(calls[0].content)["topic"] == "news"


def test_empty_news_keeps_publisher_before_broadening(provider, monkeypatch):
    import json

    _, calls = provider
    monkeypatch.setattr(get_settings(), "tavily_api_key", "test")
    assert find(source=None, query="Python releases", freshness={"max_age_days": 90}) == []
    news, scoped, general = [json.loads(call.content) for call in calls]
    assert news["topic"] == "news"
    assert scoped["include_domains"] == news["include_domains"] == ["python.org"]
    assert "topic" not in scoped and "include_domains" not in general
    assert general["start_date"] == news["start_date"]


def test_bm25_breaks_coverage_tie(provider):
    rows, _ = provider
    rows.extend([
        dict(url="/long", title="Widgets", snippet="retention limits " + "unrelated " * 120),
        dict(url="/focused", title="Widgets", snippet="retention limits"),
    ])
    assert find(query="widgets retention limits")[0]["url"].endswith("/focused")


def test_cache_separates_queries_and_bypasses_private_requests(provider, monkeypatch):
    rows, calls = provider
    monkeypatch.setattr(get_settings(), "tavily_api_key", "test")
    rows.append(dict(url="https://example.org/cache", title="Cache widgets"))
    args = dict(query="cache widgets", source=None)
    first = find(**args)
    assert first and find(**args) == first and len(calls) == 1
    find(**args, role="finance")
    find(**args, freshness={"max_age_days": 30})
    assert len(calls) == 3
    for _ in range(2):
        find(**args, account={"username": "example"})
        find(query="cache widgets")
    assert len(calls) == 7
    monkeypatch.setattr(get_settings(), "cache_enabled", False)
    find(**args)
    assert len(calls) == 8


def test_product_pricing_over_related_product(provider):
    rows, _ = provider
    rows.extend([
        dict(url="https://developers.cloudflare.com/workers-for-platforms/pricing",
             title="Cloudflare Workers pricing"),
        dict(url="https://developers.cloudflare.com/workers/platform/pricing",
             title="Cloudflare Workers pricing"),
    ])
    assert find(query="Cloudflare Workers pricing")[0]["url"].endswith("/workers/platform/pricing")


@pytest.mark.parametrize("name", ["reverse", "reserve"])
def test_vector_comparison(provider, monkeypatch, name):
    import json

    rows, calls = provider
    monkeypatch.setattr(get_settings(), "tavily_api_key", "test")
    base = "https://en.cppreference.com/w/cpp/"
    rows.extend([
        dict(url=base + "container/list/reverse", title="C++ list reverse"),
        dict(url=base + "container/vector/reserve.html", title="std::vector::reserve"),
        dict(url=base + "container/vector/capacity.html", title="std::vector::capacity"),
        dict(url=base + "algorithm/reverse.html", title="std::reverse"),
        dict(url=base + "container/vector/resize.html", title="std::vector::resize"),
    ])
    results = find(source=None, query="C++ vector capacity vs " + name)
    expected = "algorithm/reverse" if name == "reverse" else "container/vector/reserve"
    assert {r["url"] for r in results} == {
        base + "container/vector/capacity.html", base + expected + ".html",
    }
    assert len(calls) == 2
    assert all(json.loads(c.content)["include_domains"] for c in calls)


def test_vector_comparison_partial_coverage(provider, monkeypatch):
    import json

    rows, calls = provider
    monkeypatch.setattr(get_settings(), "tavily_api_key", "test")
    query = "std::vector capacity versus reverse"
    rows.append(dict(url="https://en.cppreference.com/w/cpp/container/vector/capacity.html",
                     title="std::vector::capacity"))
    assert len(find(source=None, query=query)) == 1
    assert len(calls) == 3
    assert json.loads(calls[-1].content)["query"] == query
