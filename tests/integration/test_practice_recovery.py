from concurrent.futures import ThreadPoolExecutor
import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.database.db import init_db, get_db
from app.exceptions import AppError
from app.main import create_app
from app.models.page import PageRecord
from app.repositories.page_repository import PageRepository

from app.services.search_service import SearchService
from app.services.search_intent import primary_sources
from app.services.table_evidence import align_periods
from app.services.ranking_service import row_label

SITE = "https://demo.sites.hack.produck.dev"
ACCOUNT = {"username":"tester", "password":"pass", "login_url": SITE+"/login", "cookie":"id=abc"}


def test_concurrent_page_version(tmp_path):
    db = tmp_path/"test.db"
    init_db(db)
    def write(i):
        page = PageRecord("https://example.org/", f"https://example.org/{i}",
                          "report", "2025-12-01", "abc", "v2")
        return PageRepository(db).save_page(page).id
    with ThreadPoolExecutor(12) as pool:
        assert len(set(pool.map(write, range(36)))) == 1
    with get_db(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM page_aliases").fetchone()[0] == 35


@pytest.mark.parametrize("cookie", ["id=abc", ""])
def test_private_flow(cookie, monkeypatch, tmp_path):
    db = tmp_path/"auth.db"
    monkeypatch.setattr(get_settings(), "database_url", f"sqlite:///{db}")
    monkeypatch.setattr("app.services.fetch_service.validate_safe_fetch_url", lambda url: url)
    monkeypatch.setattr("app.services.benchmark_account.validate_safe_fetch_url", lambda url: url)
    async def reply(self, request):
        if request.method == "POST":
            assert str(request.url) == SITE+"/login"
            return httpx.Response(302, headers={"Set-Cookie":"id=abc; Path=/"})
        assert request.headers["cookie"] == "id=abc"
        return httpx.Response(200, html="<p>The correct repair is replacing the valve.</p>")
    monkeypatch.setattr(httpx.AsyncHTTPTransport,"handle_async_request",reply)
    args = dict(contract="agent-search/1", url=SITE+"/thread", account=dict(ACCOUNT,cookie=cookie))
    with TestClient(create_app()) as client:
        inspected = client.post("/inspect",json=dict(args,query="repair")).json()
        args["slice_id"] = inspected["outline"][0]["slice_id"]
        assert "valve" in client.post("/open",json=args).json()["content"]
        assert client.post("/open",json=dict(args,account=dict(ACCOUNT,cookie="id=other"))).status_code == 404
        assert client.post("/open",json=dict(args,account=None)).status_code == 404
    with get_db(db) as conn:
        assert conn.execute("SELECT count(*) FROM pages").fetchone()[0] == 0


def test_ambiguous_row_and_periods():
    table = align_periods("| | | 2024 | | | 2023 |\n| Total current assets | | 22 | | | 21 |\n| Total assets | | 85 | | | 73 |")
    assert "| Total assets | 85 | 73 |" in table
    assert row_label(table, {"total","assets"}) == "Total assets"


def test_no_general_encyclopedia_for_specific_filings():
    service = SearchService()
    service.quota_until = float("inf")
    assert primary_sources("Acme FY2023 10-K assets") == ("sec.gov",)
    with pytest.raises(AppError):
        asyncio.run(service.find_sources("Acme FY2023 10-K assets"))
    result = asyncio.run(service.find_sources("RFC 9110 HTTP methods"))
    assert result[0].url == "https://www.rfc-editor.org/rfc/rfc9110.html"


def test_no_cookie_leak_on_cross_site_redirect(monkeypatch):
    from app.services.fetch_service import FetchService
    from app.schemas.common import AccountInfo
    seen = []
    monkeypatch.setattr("app.services.fetch_service.validate_safe_fetch_url", lambda url: url)
    async def reply(self, request):
        seen.append(request.url.host)
        return httpx.Response(302, headers={"Location":"https://example.com/out"})
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request",reply)
    with pytest.raises(AppError):
        asyncio.run(FetchService().fetch(SITE + "/thread", AccountInfo(**ACCOUNT)))
    assert seen == ["demo.sites.hack.produck.dev"]
