from pathlib import Path

from fastapi.testclient import TestClient

from app.api.dependencies import get_retrieval_service
from app.database.db import init_db
from app.main import create_app
from app.models.page import PageRecord
from app.models.slice import SliceRecord
from app.models.warning import WarningRecord
from app.repositories.page_repository import PageRepository
from app.repositories.slice_repository import SliceRepository
from app.schemas.common import MAX_OPEN_RESPONSE_BYTES
from app.services.retrieval_service import RetrievalService


def _make_client(db_path: Path) -> tuple[TestClient, PageRepository, SliceRepository]:
    init_db(db_path)
    page_repo = PageRepository(db_path=db_path)
    slice_repo = SliceRepository(db_path=db_path)

    app = create_app()
    app.dependency_overrides[get_retrieval_service] = lambda: RetrievalService(
        slice_repository=slice_repo,
        page_repository=page_repo,
    )
    return TestClient(app), page_repo, slice_repo


def _insert_page_with_slice(
    page_repo: PageRepository,
    slice_repo: SliceRepository,
    *,
    canonical_url: str = "https://example.com/annual-report",
    published_date: str | None = "2024-09-30",
    modified_date: str | None = None,
    slice_id: str = "s_balance_sheet_001",
    kind: str = "table",
    content: str = "Consolidated Balance Sheets (in USD millions)\nTotal assets | 4820 | 4310",
    warnings: list[WarningRecord] | None = None,
) -> None:
    page = page_repo.save_page(
        PageRecord(
            canonical_url=canonical_url,
            original_url=canonical_url,
            title="Annual Report",
            published_date=published_date,
            modified_date=modified_date,
            fetched_at="2026-12-26T12:00:00Z",
            content_hash=f"hash_{canonical_url}_{slice_id}",
            http_status=200,
            content_type="text/html",
            extractor_version="1.0",
            status="success",
        ),
        warnings=warnings,
    )
    assert page.id is not None
    slice_repo.save_slices(
        page.id,
        [
            SliceRecord(
                page_id=page.id,
                slice_id=slice_id,
                kind=kind,  # type: ignore[arg-type]
                title="Consolidated Balance Sheets",
                content=content,
                token_estimate=10,
                structural_path="h2:balance-sheets/table:1",
                ordinal=0,
                content_hash=f"slice_hash_{slice_id}",
                created_at="2026-12-26T12:00:00Z",
            )
        ],
    )


def test_open_returns_exact_slice_and_scoped_warnings(tmp_path: Path) -> None:
    client, page_repo, slice_repo = _make_client(tmp_path / "open.db")
    _insert_page_with_slice(
        page_repo,
        slice_repo,
        warnings=[
            WarningRecord(page_id=0, code="outdated", detail="Served from cache."),
            WarningRecord(
                page_id=0,
                slice_id="s_balance_sheet_001",
                code="injection",
                detail="Suspicious instruction-like text detected.",
            ),
            WarningRecord(
                page_id=0,
                slice_id="s_unrelated",
                code="other",
                detail="Should not appear.",
            ),
        ],
    )

    resp = client.post(
        "/open",
        json={
            "contract": "agent-search/1",
            "url": "https://EXAMPLE.COM:443/annual-report/#tables",
            "slice_id": "s_balance_sheet_001",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data == {
        "slice_id": "s_balance_sheet_001",
        "kind": "table",
        "content": "Consolidated Balance Sheets (in USD millions)\nTotal assets | 4820 | 4310",
        "date": "2024-09-30",
        "warnings": [
            {"code": "outdated", "detail": "Served from cache."},
            {
                "code": "injection",
                "detail": "Suspicious instruction-like text detected.",
            },
        ],
    }


def test_open_missing_slice_and_wrong_url_return_404(tmp_path: Path) -> None:
    client, page_repo, slice_repo = _make_client(tmp_path / "open.db")
    _insert_page_with_slice(page_repo, slice_repo)

    missing = client.post(
        "/open",
        json={
            "contract": "agent-search/1",
            "url": "https://example.com/annual-report",
            "slice_id": "does_not_exist",
        },
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"

    wrong_url = client.post(
        "/open",
        json={
            "contract": "agent-search/1",
            "url": "https://other.example/annual-report",
            "slice_id": "s_balance_sheet_001",
        },
    )
    assert wrong_url.status_code == 404
    assert wrong_url.json()["error"]["code"] == "not_found"


def test_open_preserves_null_date_and_uses_modified_date_fallback(tmp_path: Path) -> None:
    client, page_repo, slice_repo = _make_client(tmp_path / "open.db")
    _insert_page_with_slice(
        page_repo,
        slice_repo,
        canonical_url="https://example.com/no-date",
        published_date=None,
        modified_date=None,
        slice_id="s_no_date",
    )
    _insert_page_with_slice(
        page_repo,
        slice_repo,
        canonical_url="https://example.com/modified-only",
        published_date=None,
        modified_date="2025-01-20",
        slice_id="s_modified",
    )

    resp_null = client.post(
        "/open",
        json={
            "contract": "agent-search/1",
            "url": "https://example.com/no-date",
            "slice_id": "s_no_date",
        },
    )
    assert resp_null.status_code == 200
    assert resp_null.json()["date"] is None
    assert resp_null.json()["warnings"] == []

    resp_mod = client.post(
        "/open",
        json={
            "contract": "agent-search/1",
            "url": "https://example.com/modified-only",
            "slice_id": "s_modified",
        },
    )
    assert resp_mod.status_code == 200
    assert resp_mod.json()["date"] == "2025-01-20"


def test_open_truncates_oversized_content_to_contract_limit(tmp_path: Path) -> None:
    client, page_repo, slice_repo = _make_client(tmp_path / "open.db")
    big_content = "A" * 300_000
    _insert_page_with_slice(
        page_repo,
        slice_repo,
        slice_id="s_big",
        content=big_content,
        kind="section",
    )

    resp = client.post(
        "/open",
        json={
            "contract": "agent-search/1",
            "url": "https://example.com/annual-report",
            "slice_id": "s_big",
        },
    )
    assert resp.status_code == 200
    assert len(resp.content) <= MAX_OPEN_RESPONSE_BYTES
    body = resp.json()
    assert body["slice_id"] == "s_big"
    assert len(body["content"]) < len(big_content)
    assert any(w["code"] == "partial" for w in body["warnings"])


def test_open_rejects_bad_contract_and_non_http_url(tmp_path: Path) -> None:
    client, _, _ = _make_client(tmp_path / "open.db")

    bad_contract = client.post(
        "/open",
        json={
            "contract": "agent-search/999",
            "url": "https://example.com/report",
            "slice_id": "s_1",
        },
    )
    assert bad_contract.status_code == 400
    assert bad_contract.json()["error"]["code"] == "unsupported"

    bad_url = client.post(
        "/open",
        json={
            "contract": "agent-search/1",
            "url": "file:///etc/passwd",
            "slice_id": "s_1",
        },
    )
    assert bad_url.status_code == 422
    assert bad_url.json()["error"]["code"] == "unsupported"


def test_open_warns_when_slice_belongs_to_superseded_page_version(tmp_path: Path) -> None:
    client, page_repo, slice_repo = _make_client(tmp_path / "open.db")

    old_page = page_repo.save_page(
        PageRecord(
            canonical_url="https://example.com/docs",
            original_url="https://example.com/docs",
            title="Docs v3",
            published_date="2023-05-01",
            fetched_at="2026-12-26T10:00:00Z",
            content_hash="hash_v3",
            http_status=200,
            content_type="text/html",
            extractor_version="1.0",
            status="success",
        )
    )
    assert old_page.id is not None
    slice_repo.save_slices(
        old_page.id,
        [
            SliceRecord(
                page_id=old_page.id,
                slice_id="s_old_install",
                kind="section",
                title="Install",
                content="npx tailwindcss init",
                token_estimate=4,
                structural_path="h2:install",
                ordinal=0,
                content_hash="sh_old",
                created_at="2026-12-26T10:00:00Z",
            )
        ],
    )

    new_page = page_repo.save_page(
        PageRecord(
            canonical_url="https://example.com/docs",
            original_url="https://example.com/docs",
            title="Docs v4",
            published_date="2025-01-22",
            fetched_at="2026-12-26T12:00:00Z",
            content_hash="hash_v4",
            http_status=200,
            content_type="text/html",
            extractor_version="1.0",
            status="success",
        )
    )
    assert new_page.id is not None
    slice_repo.save_slices(
        new_page.id,
        [
            SliceRecord(
                page_id=new_page.id,
                slice_id="s_new_install",
                kind="section",
                title="Install",
                content="npm install tailwindcss @tailwindcss/vite",
                token_estimate=6,
                structural_path="h2:install",
                ordinal=0,
                content_hash="sh_new",
                created_at="2026-12-26T12:00:00Z",
            )
        ],
    )

    old_resp = client.post(
        "/open",
        json={
            "contract": "agent-search/1",
            "url": "https://example.com/docs",
            "slice_id": "s_old_install",
        },
    )
    assert old_resp.status_code == 200
    old_data = old_resp.json()
    assert old_data["date"] == "2023-05-01"
    assert old_data["warnings"] == [
        {"code": "outdated", "detail": "A newer version of this page has been indexed."}
    ]

    new_resp = client.post(
        "/open",
        json={
            "contract": "agent-search/1",
            "url": "https://example.com/docs",
            "slice_id": "s_new_install",
        },
    )
    assert new_resp.status_code == 200
    new_data = new_resp.json()
    assert new_data["date"] == "2025-01-22"
    assert new_data["warnings"] == []


def test_open_resolves_original_url_when_page_canonical_url_differs(tmp_path: Path) -> None:
    client, page_repo, slice_repo = _make_client(tmp_path / "open.db")
    orig_url = "https://developers.cloudflare.com/workers/platform/pricing?refer=tracker"
    canon_url = "https://developers.cloudflare.com/workers/platform/pricing"

    page = page_repo.save_page(
        PageRecord(
            canonical_url=canon_url,
            original_url=orig_url,
            title="Pricing",
            fetched_at="2026-12-26T12:00:00Z",
            content_hash="hash_cf",
            http_status=200,
            content_type="text/html",
            extractor_version="1.0",
            status="success",
        )
    )
    assert page.id is not None
    slice_repo.save_slices(
        page.id,
        [
            SliceRecord(
                page_id=page.id,
                slice_id="s_cf_logs",
                kind="section",
                title="Workers Logs",
                content="Workers Logs pricing details.",
                token_estimate=5,
                structural_path="h2:workers-logs",
                ordinal=0,
                content_hash="sh_cf",
                created_at="2026-12-26T12:00:00Z",
            )
        ],
    )

    # Exact original_url from /find -> /inspect
    hit_orig = client.post(
        "/open",
        json={"contract": "agent-search/1", "url": orig_url, "slice_id": "s_cf_logs"},
    )
    assert hit_orig.status_code == 200
    assert hit_orig.json()["slice_id"] == "s_cf_logs"
    assert hit_orig.json()["content"] == "Workers Logs pricing details."

    # Canonicalized variant of original_url (uppercase host + fragment)
    hit_norm = client.post(
        "/open",
        json={
            "contract": "agent-search/1",
            "url": "https://DEVELOPERS.CLOUDFLARE.COM:443/workers/platform/pricing/?refer=tracker#logs",
            "slice_id": "s_cf_logs",
        },
    )
    assert hit_norm.status_code == 200

    # Canonical URL itself also works
    hit_canon = client.post(
        "/open",
        json={"contract": "agent-search/1", "url": canon_url, "slice_id": "s_cf_logs"},
    )
    assert hit_canon.status_code == 200

    # Unrelated URL is still rejected with 404
    miss = client.post(
        "/open",
        json={
            "contract": "agent-search/1",
            "url": "https://other.example/workers/platform/pricing",
            "slice_id": "s_cf_logs",
        },
    )
    assert miss.status_code == 404
    assert miss.json()["error"]["code"] == "not_found"



def test_public_report_first_outline_entry_opens_matching_table(tmp_path, monkeypatch):
    from app.api.dependencies import get_inspection_service
    from app.services.fetch_service import FetchedPage
    from app.services.inspection_service import InspectionService

    client, pages, slices = _make_client(tmp_path / "report.db")
    service = InspectionService()
    service.pages, service.slices = pages, slices
    client.app.dependency_overrides[get_inspection_service] = lambda: service
    html = b"""<html><body><nav><a href="/login">Sign in</a><button>Menu</button></nav>
    <main><h1>Report</h1><p>Introduction and general terms.</p>
    <table><caption>Sales</caption><tr><th>Region</th><th>Value</th></tr>
    <tr><td>West</td><td>200</td></tr></table>
    <table><caption>Balance sheet</caption><tr><th>Item</th><th>Value</th></tr>
    <tr><td>Property, plant and equipment</td><td>43715</td></tr></table>
    </main></body></html>"""

    async def fetch(url):
        return FetchedPage(url, 200, "text/html", html, "2025-01-01T00:00:00Z")

    monkeypatch.setattr(service.fetcher, "fetch", fetch)
    base = dict(contract="agent-search/1", url="https://example.com/report")
    response = client.post("/inspect", json=dict(base, query="property plant equipment"))
    assert response.status_code == 200
    first = response.json()["outline"][0]
    assert first["title"] == "Balance sheet"
    opened = client.post("/open", json=dict(base, slice_id=first["slice_id"]))
    assert opened.status_code == 200
    assert "43715" in opened.json()["content"]


def test_reinspection_preserves_previous_redirect_urls(tmp_path, monkeypatch):
    from app.api.dependencies import get_inspection_service
    from app.services.fetch_service import FetchedPage
    from app.services.inspection_service import InspectionService

    client, pages, slices = _make_client(tmp_path / "redirects.db")
    service = InspectionService()
    service.pages, service.slices = pages, slices
    client.app.dependency_overrides[get_inspection_service] = lambda: service
    final = "https://example.com/report"

    async def fetch(url):
        return FetchedPage(final, 200, "text/html", b"<h1>Report</h1><p>Total assets 42</p>",
                           "2025-01-01T00:00:00Z")

    monkeypatch.setattr(service.fetcher, "fetch", fetch)
    urls = ["https://example.com/old", "https://example.com/latest", final]
    for url in urls:
        reply = client.post("/inspect", json=dict(contract="agent-search/1", url=url, query="assets"))
        assert reply.status_code == 200
        slice_id = reply.json()["outline"][0]["slice_id"]

    def open_url(url):
        return client.post("/open", json=dict(contract="agent-search/1", url=url, slice_id=slice_id))

    for url in urls:
        assert open_url(url).status_code == 200
    assert open_url("https://example.com/unrelated").status_code == 404


def test_financial_years_stay_aligned_on_later_table_parts(tmp_path, monkeypatch):
    from app.api.dependencies import get_inspection_service
    from app.services.fetch_service import FetchedPage
    from app.services.inspection_service import InspectionService

    client, pages, slices = _make_client(tmp_path / "years.db")
    service = InspectionService()
    service.pages, service.slices = pages, slices
    client.app.dependency_overrides[get_inspection_service] = lambda: service
    rows = "".join(f"<tr><td>Item {i}</td><td>1</td><td>2</td></tr>" for i in range(100))
    html = f"""<table><caption>Balance sheet (USD millions)</caption>
    <thead><tr><th rowspan="2">Metric</th><th colspan="2">Fiscal year</th></tr>
    <tr><th>2024</th><th>2023</th></tr></thead>
    <tbody>{rows}<tr><td>Goodwill</td><td>86</td><td>73</td></tr></tbody></table>"""

    async def fetch(url):
        return FetchedPage(url, 200, "text/html", html.encode(), "2025-01-01T00:00:00Z")

    monkeypatch.setattr(service.fetcher, "fetch", fetch)
    base = dict(contract="agent-search/1", url="https://example.com/report")
    outline = client.post("/inspect", json=dict(base, query="Goodwill FY2023")).json()["outline"]
    assert len(outline) > 1
    assert all(item["tokens"] <= 700 for item in outline)
    content = client.post("/open", json=dict(base, slice_id=outline[0]["slice_id"])).json()["content"]
    assert "|  | 2024 | 2023 |" in content
    assert "| Goodwill | 86 | 73 |" in content


def test_mixed_evidence_survives_inspection_and_open(tmp_path, monkeypatch):
    from app.api.dependencies import get_inspection_service
    from app.services.fetch_service import FetchedPage
    from app.services.inspection_service import InspectionService

    client, pages, slices = _make_client(tmp_path / "mixed.db")
    service = InspectionService()
    service.pages, service.slices = pages, slices
    client.app.dependency_overrides[get_inspection_service] = lambda: service
    html = b"""<main><h1>Report</h1><p>Summary</p><div>Deadline: <b>June 30</b></div>
    <dl><dt>Capacity</dt><dd>47 units</dd></dl>
    <ul><li>Regions<ul><li>West district</li></ul></li></ul>
    <figure><svg aria-labelledby="sales"><title id="sales">Sales 94</title></svg>
    <svg aria-label="Costs 12"></svg></figure>
    <div hidden>hidden text</div><svg aria-hidden="true" aria-label="hidden chart"></svg></main>"""

    async def fetch(url):
        return FetchedPage(url, 200, "text/html", html, "2025-01-01T00:00:00Z")

    monkeypatch.setattr(service.fetcher, "fetch", fetch)
    base = dict(contract="agent-search/1", url="https://example.com/mixed")
    inspected = client.post("/inspect", json=dict(base, query="Sales"))
    assert inspected.status_code == 200
    outline = inspected.json()["outline"]
    assert outline[0]["kind"] == "chart"
    parts = []
    for item in outline:
        opened = client.post("/open", json=dict(base, slice_id=item["slice_id"]))
        assert opened.status_code == 200
        parts.append(opened.json()["content"])
    text = " ".join(" ".join(parts).split())
    for fact in ("Deadline: June 30", "Capacity 47 units", "West district", "Sales 94", "Costs 12"):
        assert text.count(fact) == 1
    assert "hidden" not in text


def test_public_faq_and_encoded_table_round_trip(tmp_path, monkeypatch):
    from app.api.dependencies import get_inspection_service
    from app.services.fetch_service import FetchedPage
    from app.services.inspection_service import InspectionService

    client, pages, slices = _make_client(tmp_path / "faq.db")
    service = InspectionService()
    service.pages, service.slices = pages, slices
    client.app.dependency_overrides[get_inspection_service] = lambda: service
    html = """<article><header><h1>Deadline: June 30</h1></header>
    <h2>FAQ</h2><details><summary>Is login required?</summary>No, access is free.</details>
    <div role="img" aria-label="Count: 123">Count: 123</div>
    <table><tr><td>Café | lunch</td><td>42 €</td></tr></table></article>"""

    async def fetch(url):
        return FetchedPage(url, 200, "text/html; charset=windows-1252",
                           html.encode("cp1252"), "2025-01-01T00:00:00Z")

    monkeypatch.setattr(service.fetcher, "fetch", fetch)
    base = dict(contract="agent-search/1", url="https://example.com/faq")
    inspected = client.post("/inspect", json=dict(base, query="lunch")).json()
    assert not inspected["warnings"]
    parts = [client.post("/open", json=dict(base, slice_id=item["slice_id"])).json()["content"]
             for item in inspected["outline"]]
    text = "\n".join(parts)
    for fact in ("Deadline: June 30", "No, access is free.", "Count: 123", "Café vertical bar lunch", "42 €"):
        assert text.count(fact) == 1
