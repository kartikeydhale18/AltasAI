from pathlib import Path
import asyncio
from types import SimpleNamespace

import httpx
import pytest

from app.exceptions import AppError
from app.services import fetch_service
from app.services.extraction_service import ExtractionService
from app.services.fetch_service import FetchedPage
from app.services.inspection_service import InspectionService
from app.services.slicing_service import SlicingService


FIXTURE = Path(__file__).parents[1] / "fixtures" / "sample_page.html"


def test_login_page_returns_login_required_warning_instead_of_empty_result() -> None:
    html = """<!doctype html><html><head><title>Sign in</title></head><body>
    <main><h1>Please sign in</h1><form><label>Email</label>
    <input type='email'><input type='password'><button>Log in</button></form></main>
    </body></html>"""

    document = ExtractionService().extract(html, "https://example.com/private")

    assert ("login_required", "This page appears to require sign-in; its protected content was not available.") in document.warnings
    assert document.raw_sections == []
    assert document.raw_tables == []
    assert document.raw_charts == []
    assert SlicingService().build_slices(1, "page-hash", document) == []


def test_inspect_extraction_preserves_table_headers_rows_and_chart_labels() -> None:
    source = FIXTURE.read_text(encoding="utf-8")
    source = source.replace(
        "  </main>",
        """    <figure><img alt="Revenue by year chart"><figcaption>Revenue trend</figcaption></figure>
  </main>""",
    )

    document = ExtractionService().extract(source, "https://example.com/report")
    slices = SlicingService().build_slices(1, "page-hash", document)

    tables = [item for item in slices if item.kind == "table"]
    charts = [item for item in slices if item.kind == "chart"]
    assert len(tables) == 1
    assert "Line Item | 2024 | 2023" in tables[0].content
    assert "Total assets | 4820 | 4310" in tables[0].content
    assert tables[0].title == "Consolidated Balance Sheets (in USD millions)"
    assert len(charts) == 1
    assert charts[0].title == "Revenue trend"
    assert "Revenue by year chart" in charts[0].content


def test_inspect_recognizes_sso_and_subscriber_gates_without_password_field() -> None:
    html = """<html><head><title>Subscriber access</title></head><body>
    <main><h1>Sign in to continue reading</h1>
    <p>This article is for subscribers only.</p>
    <a href="/auth/sso">Continue with your organization</a></main>
    </body></html>"""

    document = ExtractionService().extract(html, "https://example.com/article")

    assert [code for code, _ in document.warnings] == ["login_required"]
    assert document.raw_sections == []
    assert SlicingService().build_slices(1, "page-hash", document) == []


def test_inspect_keeps_multirow_table_headers_and_unwrapped_accessible_chart() -> None:
    html = """<html><body><main>
    <h1>Operations report</h1>
    <table><caption>Regional units, USD millions</caption>
      <thead><tr><th rowspan="2">Region</th><th colspan="2">Fiscal year</th></tr>
      <tr><th>2024</th><th>2025</th></tr></thead>
      <tbody><tr><th scope="row">North</th><td>14</td><td>18</td></tr></tbody>
    </table>
    <div role="img" aria-label="Quarterly sales trend: Q1 14, Q2 18"></div>
    </main></body></html>"""

    document = ExtractionService().extract(html, "https://example.com/operations")
    slices = SlicingService().build_slices(2, "another-page-hash", document)

    table = next(item for item in slices if item.kind == "table")
    chart = next(item for item in slices if item.kind == "chart")
    assert "Region | Fiscal year |" in table.content
    assert "2024 | 2025" in table.content
    assert "North | 14 | 18" in table.content
    assert "USD millions" in table.title
    assert chart.title == "Quarterly sales trend: Q1 14, Q2 18"
    assert chart.content.endswith("Quarterly sales trend: Q1 14, Q2 18")


def test_slice_ids_are_repeatable_for_same_page_version_and_structure() -> None:
    html = "<html><body><main><h1>Terms</h1><p>Payment is due within 30 days.</p></main></body></html>"
    extractor = ExtractionService()
    first = extractor.extract(html, "https://example.com/terms")
    second = extractor.extract(html, "https://example.com/terms")
    slicer = SlicingService()

    first_ids = [item.slice_id for item in slicer.build_slices(7, "stable-hash", first)]
    second_ids = [item.slice_id for item in slicer.build_slices(7, "stable-hash", second)]

    assert first_ids == second_ids


def test_fetch_reports_http_403_as_access_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    real_async_client = httpx.AsyncClient

    def client_with_forbidden_response(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(lambda _request: httpx.Response(403, text="Forbidden"))
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(fetch_service.httpx, "AsyncClient", client_with_forbidden_response)
    monkeypatch.setattr(fetch_service, "validate_safe_fetch_url", lambda url: url)

    with pytest.raises(AppError) as error:
        asyncio.run(fetch_service.FetchService().fetch("https://example.com/private"))

    assert error.value.code == "blocked"
    assert error.value.status_code == 403


def test_markdown_xml_and_plain_text_documents_produce_slices() -> None:
    extractor = ExtractionService()
    markdown = extractor.extract(
        "# Release notes\n\n| Release | Status |\n| --- | --- |\n| 4.2 | Stable |",
        "https://example.com/releases.md",
        "text/markdown",
    )
    plain = extractor.extract("A plain text filing with useful evidence.", "https://example.com/filing.txt", "text/plain")
    xml = extractor.extract(
        "<report><h1>XML report</h1><p>Revenue increased by 12 percent.</p></report>",
        "https://example.com/report.xml",
        "application/xml",
    )

    assert markdown.raw_tables and "4.2 | Stable" in markdown.raw_tables[0]["content"]
    assert plain.raw_sections[0]["content"] == "A plain text filing with useful evidence."
    assert xml.raw_sections[0]["title"] == "XML report"
    assert all(SlicingService().build_slices(1, "content-hash", doc) for doc in (markdown, plain, xml))


def test_large_sections_and_tables_are_split_below_target_and_repeat_headers() -> None:
    long_section = "\n\n".join(f"Paragraph {i}: " + ("evidence " * 80) for i in range(20))
    header = "Metric | Year | Value\n--- | --- | ---"
    rows = "\n".join(f"Metric {i} | 2025 | " + ("data " * 30) for i in range(80))
    html = f"<html><body><main><h1>Long section</h1><p>{long_section}</p><table><caption>Large table</caption><tr><th>Metric</th><th>Year</th><th>Value</th></tr>" + "".join(
        f"<tr><td>Metric {i} {'data ' * 30}</td><td>2025</td><td>{i}</td></tr>" for i in range(80)
    ) + "</table></main></body></html>"

    document = ExtractionService().extract(html, "https://example.com/large")
    slices = SlicingService().build_slices(1, "large-hash", document)
    section_slices = [item for item in slices if item.kind == "section"]
    table_slices = [item for item in slices if item.kind == "table"]

    assert len(section_slices) > 1
    assert len(table_slices) > 1
    assert all(item.token_estimate <= 700 for item in section_slices + table_slices)
    assert all("Metric | Year | Value" in item.content for item in table_slices)
    assert all("--- | --- | ---" in item.content for item in table_slices)


def test_relevance_ranking_happens_before_200_slice_limit_and_keeps_source_url() -> None:
    class FakeFetcher:
        async def fetch(self, _url):
            headings = "".join(
                f"<h2>Section {i}</h2><p>{'needle evidence' if i == 204 else 'ordinary material'} item {i}</p>"
                for i in range(205)
            )
            html = f'<html><head><link rel="canonical" href="https://example.com/docs/current" /></head><body><main>{headings}</main></body></html>'
            return FetchedPage("https://example.com/docs/v18", 200, "text/html", html.encode(), "2025-01-01T00:00:00+00:00")

    class FakePages:
        saved_page = None

        def save_page(self, page):
            page.id = 42
            self.saved_page = page
            return page

        def save_warnings(self, _page_id, _warnings):
            return None

    class FakeSlices:
        saved = None

        def save_slices(self, _page_id, records):
            self.saved = list(records)
            return list(records)

    service = InspectionService()
    service.fetcher = FakeFetcher()
    service.pages = FakePages()
    service.slices = FakeSlices()

    response = asyncio.run(service.inspect_page("https://example.com/docs/v18", "needle"))

    assert len(service.slices.saved) == 200
    assert any("needle evidence" in item.title or "needle evidence" in item.content for item in service.slices.saved)
    assert service.pages.saved_page.canonical_url == "https://example.com/docs/v18"
    assert len(response.outline) == 200


def test_public_navigation_does_not_hide_article():
    html = """<html><body><nav><a href="/login">Sign in</a><button>Menu</button></nav>
    <h1>Pricing</h1><p>Requests cost five cents each.</p></body></html>"""
    doc = ExtractionService().extract(html, "https://example.com/pricing")
    assert any("five cents" in section["content"] for section in doc.raw_sections)


def test_anonymous_table_outline_uses_matching_label():
    from types import SimpleNamespace
    from app.services.inspection_service import _outline_title

    table = SimpleNamespace(kind="table", title="Table 4",
                            content="| Revenue | 12 |\n| Total assets | 40 |")
    assert _outline_title(table, {"assets"}) == "Table 4 — Total assets"


def test_sidebar_membership_notice_does_not_hide_public_hours():
    html = """<main><h1>Hours</h1><p>Open daily at 9 AM.</p>
    <aside>Members only</aside></main>"""
    doc = ExtractionService().extract(html, "https://example.com/hours")
    assert "login_required" not in {code for code, _ in doc.warnings}
    assert any("9 AM" in section["content"] for section in doc.raw_sections)


@pytest.mark.parametrize("header_words,row_words", [(1, 532), (1, 1200), (600, 20), (530, 60)])
def test_table_budget_includes_header_and_preserves_data(header_words, row_words):
    from app.services.extraction_service import ExtractedDocument

    header = "| " + "Metric " * header_words + "| 2025 |\n| --- | --- |"
    row = "| " + "evidence " * row_words + "| 42 |"
    doc = ExtractedDocument("Report", "https://example.com/report",
                            raw_tables=[{"content": header + "\n" + row}])
    parts = SlicingService().build_slices(1, "report", doc)
    assert all(part.token_estimate <= 700 for part in parts)
    if header_words == 1:
        assert all(part.content.startswith(header) for part in parts)
    text = " ".join(part.content for part in parts)
    assert text.count("evidence") == row_words
    assert text.count("Metric") >= header_words
    assert text.count("42") == 1


def test_fiscal_year_ranks_matching_table_before_older_report():
    records = [SimpleNamespace(title="Balance sheet", ordinal=i,
                               content=f"| Metric | {year} |\n| Goodwill | 42 |")
               for i, year in enumerate((2022, 2023))]
    assert InspectionService._rank_records(records, "FY2023 Goodwill")[0] is records[1]


def test_merged_financial_cells_keep_later_amounts_in_their_columns():
    html = """<table><thead><tr><td>Metric</td><td colspan="2">2024</td>
    <td colspan="2">2023</td></tr></thead>
    <tr><td>Assets</td><td>$</td><td>500</td><td>$</td><td>400</td></tr>
    <tr><td>Debt</td><td colspan="2">50</td><td>$</td><td>30</td></tr></table>"""
    table = ExtractionService().extract(html, "https://example.com").raw_tables[0]
    assert "| Metric | 2024 |  | 2023 |  |" in table["content"]
    assert "| Debt | 50 |  | $ | 30 |" in table["content"]


def test_matching_table_row_label_outweighs_incidental_div_mention():
    intro = "Total assets in the annual report are discussed in the notes. " * 2
    html = f"""<div>{intro}</div><table><tr><th>Metric</th><th>Year</th></tr>
    <tr><td>Total assets</td><td>4200</td></tr>
    <tr><td>Total liabilities</td><td>300</td></tr></table>"""
    doc = ExtractionService().extract(html, "https://example.com")
    records = SlicingService().build_slices(1, "report", doc)
    assert InspectionService._rank_records(records, "total assets")[0].kind == "table"


def test_fetch_preserves_http_charset(monkeypatch):
    client = httpx.AsyncClient
    payload = "<p>Prix: 42 € — café.</p>".encode("cp1252")
    transport = httpx.MockTransport(lambda req: httpx.Response(
        200, headers={"Content-Type": 'text/html; charset="windows-1252"'}, content=payload))
    monkeypatch.setattr(fetch_service.httpx, "AsyncClient",
                        lambda **kwargs: client(transport=transport, **kwargs))
    monkeypatch.setattr(fetch_service, "validate_safe_fetch_url", lambda url: url)
    page = asyncio.run(fetch_service.FetchService().fetch("https://example.com"))
    doc = ExtractionService().extract(page.body, page.final_url, page.content_type)
    assert doc.raw_sections[0]["content"] == "Prix: 42 € — café."


def test_literal_pipe_is_not_a_column_in_outline_or_split_header():
    from app.services.inspection_service import _outline_title
    from app.services.slicing_service import _split_table

    text = "| Name | Value |\n| Café \\| lunch | 42 |"
    record = SimpleNamespace(kind="table", title="Table 1", content=text)
    assert _outline_title(record, {"lunch"}) == "Table 1 — Café | lunch"
    header = "| Metric \\| unit | Value |\n| A | 42 |"
    result = _split_table(header)[0].splitlines()
    assert result[0] == r"| Metric \| unit | Value |"
    assert result[1] == "| --- | --- |"
    assert result[2] == "| A | 42 |"
