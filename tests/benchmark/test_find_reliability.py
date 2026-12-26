"""Offline HTTP-level failure, recovery, and concurrency checks for /find."""
import asyncio
from collections import Counter

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import create_app
from app.providers.search.base import RawSearchResult
from app.providers.search.tavily import TavilySearchProvider
from app.schemas.common import ErrorResponse, MAX_FIND_RESPONSE_BYTES
from app.schemas.find import FindResponse

QUERY = {"contract": "agent-search/1", "query": "Widgets"}
GOOD = {"url": "https://example.org/guide", "title": "Widgets"}


@pytest.fixture
def upstream(monkeypatch):
    queue = []
    monkeypatch.setattr(get_settings(), "tavily_api_key", "offline-test")

    async def handle(self, request):
        assert request.url.host == "api.tavily.com"
        response = queue.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        yield queue, client


@pytest.mark.parametrize("failure", [
    httpx.ReadTimeout("upstream-detail"),
    httpx.ConnectError("upstream-detail"),
    httpx.Response(503, text="upstream-detail"),
    httpx.Response(200, content=b'{"results":['),
    httpx.Response(200, json={"results": {"wrong": True}}),
    httpx.Response(200, content=b"x" * 2049),
], ids=["timeout", "connection", "outage", "truncated", "wrong-shape", "oversize"])
def test_failure_then_recovery(upstream, failure, monkeypatch):
    queue, client = upstream
    monkeypatch.setattr(get_settings(), "http_max_response_bytes", 2048)
    queue.extend([failure, httpx.Response(200, json={"results": [GOOD]})])
    failed = client.post("/find", json=QUERY)
    assert failed.status_code == 502
    ErrorResponse.model_validate_json(failed.content)
    assert "upstream-detail" not in failed.text
    retry = client.post("/find", json=QUERY)
    assert retry.status_code == 200 and retry.json()["results"][0]["url"] == GOOD["url"]
    assert client.post("/find", json=QUERY).json() == retry.json()
    assert not queue


def test_mixed_invalid_rows_and_missing_metadata(upstream):
    queue, client = upstream
    queue.append(httpx.Response(200, json={"results": [
        None, 42, {}, {"url": 3}, {"url": "bad", "title": "Widgets"},
        {"url": "https://example.org/widgets", "date": "yesterday", "title": None},
        GOOD, dict(GOOD, url=GOOD["url"] + "?utm_source=duplicate"),
    ]}))
    response = client.post("/find", json=QUERY)
    results = FindResponse.model_validate_json(response.content).results
    assert {r.url for r in results} == {GOOD["url"], "https://example.org/widgets"}
    assert len(results) == 2 and all(r.date is None for r in results)


def test_unicode_byte_budget(upstream):
    queue, client = upstream
    rows = [dict(GOOD, url=f"https://example.org/{i}/" + "界" * 3500,
                 title="Widgets " + "文" * 500) for i in range(120)]
    queue.append(httpx.Response(200, json={"results": rows}))
    response = client.post("/find", json=QUERY)
    assert len(response.content) <= MAX_FIND_RESPONSE_BYTES
    assert 0 < len(FindResponse.model_validate_json(response.content).results) < 10


def test_concurrent_role_and_age_isolation(monkeypatch):
    calls = Counter()

    async def search(self, query, role=None):
        calls[role, self.max_age_days] += 1
        await asyncio.sleep(0.03)
        url = f"https://example.org/{role}/{self.max_age_days}"
        return [RawSearchResult(url, "Widgets")]

    monkeypatch.setattr(TavilySearchProvider, "search", search)

    async def run():
        transport = httpx.ASGITransport(app=create_app())
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            async def check(role, age):
                payload = dict(QUERY, role=role, freshness={"max_age_days": age})
                response = await client.post("/find", json=payload)
                assert response.json()["results"][0]["url"] == f"https://example.org/{role}/{age}"

            pairs = [(role, age) for role in ("finance", "security", "engineering", "sales")
                     for age in (1, 7, 30, 90, 365)]
            await asyncio.gather(*(check(*pair) for pair in pairs * 5))
            assert calls == Counter(pairs)

    asyncio.run(run())


def test_persistent_limits_recovery_and_isolation(upstream, monkeypatch):
    from app.providers.search.cooldown import ProviderCooldown
    from app.providers.search.supplied_url import SuppliedSearchURLProvider
    from app.services.search_service import SearchService

    queue, client = upstream
    now = 0
    service = SearchService()
    service.cooldown = ProviderCooldown(clock=lambda: now)
    client.app.state.search_service = service
    queue.extend([
        httpx.Response(200, json={"results": [GOOD]}),
        httpx.Response(429, headers={"Retry-After": "60"}, text="upstream-detail"),
        httpx.Response(200, json={"results": [GOOD]}),
    ])
    warm = client.post("/find", json=QUERY)
    assert warm.status_code == 200
    for now in range(10):
        limited = client.post("/find", json=dict(QUERY, query=f"Widgets {now}"))
        assert limited.status_code == 502
        assert int(limited.headers["Retry-After"]) == 60 - now
        ErrorResponse.model_validate_json(limited.content)
        assert "upstream-detail" not in limited.text
    assert len(queue) == 1
    assert client.post("/find", json=QUERY).json() == warm.json()

    async def supplied(self, query, role=None):
        return [RawSearchResult("https://example.org/supplied", "Widgets")]

    monkeypatch.setattr(SuppliedSearchURLProvider, "search", supplied)
    source = {"search_url": "https://search.example.org/"}
    direct = client.post("/find", json=dict(QUERY, source=source))
    assert direct.json()["results"][0]["url"].endswith("/supplied")
    now = 60
    assert client.post("/find", json=dict(QUERY, query="Widgets 0")).status_code == 200
    assert not queue


def test_retry_header_formats():
    from datetime import datetime, timedelta, timezone
    from email.utils import format_datetime

    from app.providers.search.cooldown import retry_seconds

    deadline = datetime.now(timezone.utc) + timedelta(seconds=90)
    assert 88 <= retry_seconds(format_datetime(deadline, usegmt=True)) <= 90
    assert retry_seconds("0") == 0
    assert retry_seconds(None) == retry_seconds("invalid") == 30


def test_no_fallback_during_cooldown(upstream):
    queue, client = upstream
    queue.append(httpx.Response(429, headers={"Retry-After": "60"}))
    response = client.post("/find", json=dict(QUERY, query="Python releases"))
    assert response.status_code == 502 and response.headers["Retry-After"] == "60"
    assert not queue
