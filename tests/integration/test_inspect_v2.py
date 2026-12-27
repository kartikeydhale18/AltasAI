"""End-to-end contract checks with deterministic, offline upstream documents."""
import asyncio
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_inspection_service, get_retrieval_service
from app.database.db import init_db
from app.main import create_app
from app.providers.search.base import RawSearchResult
from app.providers.search.tavily import TavilySearchProvider
from app.repositories.page_repository import PageRepository
from app.repositories.slice_repository import SliceRepository
from app.services.extraction_service import ExtractionService
from app.services.fetch_service import FetchedPage, FetchService
from app.services.inspection_service import InspectionService
from app.services.retrieval_service import RetrievalService


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    db = tmp_path / "v2.sqlite"
    init_db(db)
    service = InspectionService()
    service.pages = PageRepository(db)
    service.slices = SliceRepository(db)
    retrieval = RetrievalService(page_repository=service.pages, slice_repository=service.slices)
    app = create_app()
    app.dependency_overrides[get_inspection_service] = lambda: service
    app.dependency_overrides[get_retrieval_service] = lambda: retrieval
    client = TestClient(app)

    async def search(self, query, role=None):
        return [RawSearchResult("https://example.org/latest", query)]

    monkeypatch.setattr(TavilySearchProvider, "search", search)

    def run(query, html):
        async def fetch(url):
            assert url == "https://example.org/latest"
            return FetchedPage("https://example.org/filing", 200, "text/html",
                               html.encode(), "2025-01-01T00:00:00Z")

        monkeypatch.setattr(service.fetcher, "fetch", fetch)

        def post(path, **fields):
            result = client.post(path, json=dict(contract="agent-search/1", **fields))
            assert result.status_code == 200
            assert len(result.content) <= (262144 if path == "/open" else 65536)
            return result.json()

        url = post("/find", query=query)["results"][0]["url"]
        report = post("/inspect", url=url, query=query)

        def read(index):
            item = report["outline"][index]
            body = post("/open", url=url, slice_id=item["slice_id"])
            assert item["kind"] == body["kind"]
            return body

        return report, read
    return run


def test_first_open_has_requested_row_year_units_and_date(pipeline):
    report, read = pipeline("Total assets in Example FY2024 annual report", """
        <script type="application/ld+json">
        {"@graph":[{"@type":"Report","datePublished":"2024-12-14"}]}</script>
        <h1>Example annual report</h1><p>Total assets in Example FY2024 annual report</p>
        <table><caption>Prior years</caption><tr><th>Metric</th><th>2022</th></tr>
        <tr><td>Total assets</td><td>70</td></tr></table>
        <table><caption>Balance sheet (USD millions)</caption>
        <tr><th>Metric</th><th>2024</th><th>2023</th></tr>
        <tr><td>Total assets</td><td>94</td><td>83</td></tr></table>""")
    assert len(report["outline"]) >= 3
    body = read(0)
    assert body["date"] == "2024-12-14"
    assert body["kind"] == "table"
    for value in ("2024", "2023", "USD millions", "Total assets | 94 | 83"):
        assert value in body["content"]


def test_repeated_queries_reorder_without_changing_slice_identity(pipeline):
    html = "".join(f"<h2>{name}</h2><p>{'Detailed report for this quarter. ' * 5}{fact}</p>"
                   for name, fact in [("Rainfall", "28 mm"), ("Wind speed", "52 mph")])
    first, read = pipeline("rainfall", html)
    second, other = pipeline("wind speed", html)
    assert first["outline"][0]["slice_id"] == second["outline"][1]["slice_id"]
    assert "28 mm" in read(0)["content"]
    assert "52 mph" in other(0)["content"]


def test_budget_trims_before_storage_without_dropping_top_hit(pipeline):
    html = "".join(f"<h2>{'報告' * 100} {n}</h2><p>Item {n}</p>" for n in range(205))
    report, read = pipeline("target", html + "<h2>target</h2><p>target 581</p>")
    assert 0 < len(report["outline"]) < 200
    assert report["warnings"][0]["code"] == "partial"
    assert "581" in read(0)["content"]
    assert read(-1)["content"]


def test_pdf_salvages_other_pages_and_plain_text_fallback(monkeypatch):
    first, second, last = Mock(), Mock(), Mock()
    first.extract_text.return_value = "Cost     123"
    second.extract_text.side_effect = ValueError("font")
    last.extract_text.side_effect = [ValueError("layout"), "End of report"]
    monkeypatch.setattr("pypdf.PdfReader", lambda stream: Mock(metadata=None, pages=[first, second, last]))
    doc = ExtractionService().extract(b"pdf", "https://example.org/file.pdf", "application/pdf")
    assert [s["path"] for s in doc.raw_sections] == ["pdf:page:1", "pdf:page:3"]
    assert doc.warnings[0][0] == "partial"


def test_transient_gateway_failure_retried_once(monkeypatch):
    replies = [httpx.Response(503), httpx.Response(200, text="Available")]
    client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: replies.pop(0))
    monkeypatch.setattr("app.services.fetch_service.validate_safe_fetch_url", lambda url: url)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=transport, **kw))
    assert asyncio.run(FetchService().fetch("https://example.org")).body == b"Available"
    assert not replies


def test_distant_requested_rows_open_together_without_replacing_originals(pipeline):
    rows = "".join(f"<tr><td>Expense {i}</td><td>{i}</td></tr>" for i in range(200))
    html = f"""<table><caption>Expenses in USD millions</caption>
    <tr><th>Metric</th><th>2024</th></tr>
    <tr><td>Insurance</td><td>29</td></tr>{rows}
    <tr><td>Fuel</td><td>73</td></tr></table>"""
    report, read = pipeline("Insurance and fuel 2024", html)
    assert "selected rows" in report["outline"][0]["title"]
    original, _ = pipeline("Fuel 2024", html)
    assert {s["slice_id"] for s in original["outline"]} == {s["slice_id"] for s in report["outline"][1:]}
    text = read(0)["content"]
    assert "USD millions" in text and "2024" in text
    assert "Insurance | 29" in text and "Fuel | 73" in text
    assert "Expense 99" not in text
