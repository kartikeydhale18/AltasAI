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


def test_navbar_sign_in_button_does_not_wipe_real_article() -> None:
    html = """<html><body>
    <header><nav><a href="/login">Sign in</a><button>Menu</button></nav></header>
    <main>
      <h1>Fenwick Mail 8.2 release notes</h1>
      <p>Fenwick Mail 8.2 adds faster search indexing and improved webhook retries for enterprise teams.</p>
      <p>If you previously enabled legacy sync, review the updated timeout configuration before upgrading.</p>
      <button>Copy command</button>
    </main>
    </body></html>"""

    document = ExtractionService().extract(html, "https://example.com/releases/8-2")

    assert not any(code == "login_required" for code, _ in document.warnings)
    assert len(document.raw_sections) == 1
    assert "faster search indexing" in document.raw_sections[0]["content"]


def test_inline_svg_chart_inside_figure_is_preserved() -> None:
    html = """<html><body><main>
      <figure>
        <svg aria-label="Monthly active users rising from 10k to 45k"></svg>
        <figcaption>User growth chart</figcaption>
      </figure>
    </main></body></html>"""

    document = ExtractionService().extract(html, "https://example.com/growth")

    assert len(document.raw_charts) == 1
    assert document.raw_charts[0]["title"] == "User growth chart"
    assert "10k to 45k" in document.raw_charts[0]["content"]


def test_fetch_forwards_cookie_only_to_same_host_and_retries_transient_503(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.schemas.common import AccountInfo

    real_async_client = httpx.AsyncClient
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("cookie")))
        if str(request.url) == "https://auth.example/thread":
            return httpx.Response(302, headers={"location": "https://other.example/public"})
        if len(seen) == 2:
            return httpx.Response(503, text="Temporary failure")
        return httpx.Response(200, headers={"content-type": "text/html"}, text="<html><body><p>ok</p></body></html>")

    def make_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(fetch_service.httpx, "AsyncClient", make_client)
    monkeypatch.setattr(fetch_service, "validate_safe_fetch_url", lambda url: url)

    page = asyncio.run(
        fetch_service.FetchService().fetch(
            "https://auth.example/thread",
            account=AccountInfo(cookie="session=secret-token"),
        )
    )
    assert page.status_code == 200
    assert seen[0] == ("https://auth.example/thread", "session=secret-token")
    assert all(cookie is None for url, cookie in seen if "other.example" in url)


def test_inspect_turns_upstream_403_and_502_into_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.exceptions import AppError
    from app.services.inspection_service import InspectionService

    service = InspectionService()

    async def raise_403(*args, **kwargs):
        raise AppError("blocked", "The page requires access or blocked the request.", 403)

    monkeypatch.setattr(service.fetcher, "fetch", raise_403)
    res_403 = asyncio.run(service.inspect_page("https://blocked.example/page", "pricing"))
    assert res_403.outline == []
    assert res_403.warnings and "access_forbidden_bot_or_paywall" in res_403.warnings[0].detail

    async def raise_502(*args, **kwargs):
        raise AppError("blocked", "The page could not be fetched safely.", 502)

    monkeypatch.setattr(service.fetcher, "fetch", raise_502)
    res_502 = asyncio.run(service.inspect_page("https://slow.example/page", "pricing"))
    assert res_502.outline == []
    assert res_502.warnings and "upstream_server_error" in res_502.warnings[0].detail
