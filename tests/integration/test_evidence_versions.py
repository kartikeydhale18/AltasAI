import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_inspection_service, get_retrieval_service
from app.database.db import init_db
from app.main import create_app
from app.repositories.page_repository import PageRepository
from app.repositories.slice_repository import SliceRepository
from app.services.fetch_service import FetchedPage
from app.services.inspection_service import InspectionService
from app.services.retrieval_service import RetrievalService


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    db = tmp_path / "evidence.db"
    init_db(db)
    service = InspectionService()
    service.pages, service.slices = PageRepository(db), SliceRepository(db)
    retrieval = RetrievalService(page_repository=service.pages, slice_repository=service.slices)
    app = create_app()
    app.dependency_overrides[get_inspection_service] = lambda: service
    app.dependency_overrides[get_retrieval_service] = lambda: retrieval
    client = TestClient(app)
    base = dict(contract="agent-search/1", url="https://example.com/report")

    def inspect(html, query="price", charset="utf-8"):
        async def fetch(url):
            return FetchedPage(url, 200, f"text/html; charset={charset}", html.encode(charset),
                               "2025-01-01T00:00:00Z")
        monkeypatch.setattr(service.fetcher, "fetch", fetch)
        response = client.post("/inspect", json=dict(base, query=query))
        assert response.status_code == 200 and len(response.content) <= 65536
        return response.json()["outline"]

    def read(item):
        response = client.post("/open", json=dict(base, slice_id=item["slice_id"]))
        assert response.status_code == 200
        return response.json()["content"]

    return inspect, read


def test_non_utf8_versions_keep_original_evidence(evidence):
    inspect, read = evidence
    first = inspect("<p>Price: £42</p>", charset="windows-1252")[0]
    assert first == inspect("<p>Price: £42</p>", charset="windows-1252")[0]
    second = inspect("<p>Price: €42</p>", charset="windows-1252")[0]
    assert read(first) == "Price: £42"
    assert read(second) == "Price: €42"
    assert first["slice_id"] != second["slice_id"]


def test_open_includes_heading_fact(evidence):
    inspect, read = evidence
    item = inspect("<h1>Price: £42</h1><p>Pay today.</p>")[0]
    assert read(item).split() == ["Price:", "£42", "Pay", "today."]


def test_merged_headings_keep_each_fact_once(evidence):
    inspect, read = evidence
    outline = inspect("<h1>Price: £42</h1><p>Pay today.</p><h2>Tax: 5%</h2><p>Included.</p>")
    text = " ".join(map(read, outline))
    assert text.count("Price: £42") == text.count("Tax: 5%") == 1


def test_oversized_multibyte_heading_keeps_body_accessible(evidence):
    inspect, read = evidence
    heading = "年度報告 " * 6000
    outline = inspect(f"<h1>{heading}</h1><p>Revenue 42</p>", "Revenue")
    assert outline and "Revenue 42" in read(outline[0])
    assert all(item["tokens"] <= 700 for item in outline)
    assert sum(read(item).count("年度報告") for item in outline) == 6000


def test_same_bytes_with_changed_charset_preserve_both_versions(evidence):
    inspect, read = evidence
    first = inspect("<p>Price: €42</p>", charset="windows-1252")[0]
    second = inspect("<p>Price: Ç42</p>", charset="cp437")[0]
    assert read(first) == "Price: €42"
    assert read(second) == "Price: Ç42"


def test_heading_stays_next_to_body_after_merging(evidence):
    inspect, read = evidence
    html = ("<h2>Price: £42</h2><p>Pay today.</p><h2>Tax: 5%</h2>"
            "<p>Tax is included in the total amount shown on the final order receipt.</p>")
    text = read(inspect(html)[0])
    assert text.startswith("Price: £42\n\nPay today.\n\nTax: 5%\n\nTax is included")


def test_continuous_text_end_is_searchable_and_opens(evidence):
    inspect, read = evidence
    passage = "数据" * 46000 + "金额42"
    outline = inspect(f"<p>{passage}</p>", "金额42")
    assert 1 < len(outline) <= 200
    assert read(outline[0]).endswith("金额42")
    parts = sorted(outline, key=lambda item: int(item["title"].split("part ")[1].split("/")[0]))
    assert "".join(read(item) for item in parts) == passage


def test_open_preserves_table_scale_and_article_footer(evidence):
    inspect, read = evidence
    markup = """<article><h1>Members only benefits</h1><p>Amounts in USD millions.</p>
    <table><tr><td>Revenue</td><td>42</td></tr></table>
    <footer>Updated June 12</footer></article><footer>Site menu</footer>"""
    outline = inspect(markup, "Revenue")
    table = read(next(item for item in outline if item["kind"] == "table"))
    assert "USD millions" in table and "Revenue: 42." in table
    assert "|" not in table
    text = " ".join(read(item) for item in outline)
    assert "Updated June 12" in text and "Site menu" not in text
