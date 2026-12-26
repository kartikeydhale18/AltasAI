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
