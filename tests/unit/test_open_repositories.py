from pathlib import Path

from app.database.db import init_db
from app.models.page import PageRecord
from app.models.slice import SliceRecord
from app.models.warning import WarningRecord
from app.repositories.page_repository import PageRepository
from app.repositories.slice_repository import SliceRepository


def _seed_sample_page(db_path: Path) -> tuple[PageRecord, list[SliceRecord]]:
    init_db(db_path)
    page_repo = PageRepository(db_path=db_path)
    slice_repo = SliceRepository(db_path=db_path)

    page = page_repo.save_page(
        PageRecord(
            canonical_url="https://example.com/annual-report",
            original_url="https://Example.com/annual-report/",
            title="Annual Report",
            published_date="2024-09-30",
            modified_date="2024-10-05",
            fetched_at="2026-12-26T12:00:00Z",
            content_hash="hash_page_1",
            http_status=200,
            content_type="text/html",
            extractor_version="1.0",
            status="success",
        ),
        warnings=[
            WarningRecord(page_id=0, code="partial", detail="Page-level warning."),
            WarningRecord(
                page_id=0,
                slice_id="s_table_1",
                code="injection",
                detail="Slice-specific warning for table 1.",
            ),
            WarningRecord(
                page_id=0,
                slice_id="s_other_2",
                code="other",
                detail="Warning for another slice.",
            ),
        ],
    )
    assert page.id is not None

    saved_slices = slice_repo.save_slices(
        page.id,
        [
            SliceRecord(
                page_id=page.id,
                slice_id="s_table_1",
                kind="table",
                title="Consolidated Balance Sheets",
                content="Total assets: 4820 (2024)",
                token_estimate=12,
                structural_path="h2:balance-sheets/table:1",
                ordinal=0,
                content_hash="hash_slice_1",
                created_at="2026-12-26T12:00:00Z",
            ),
            SliceRecord(
                page_id=page.id,
                slice_id="s_other_2",
                kind="section",
                title="Financial Summary",
                content="Revenue grew in FY2024.",
                token_estimate=6,
                structural_path="h2:summary",
                ordinal=1,
                content_hash="hash_slice_2",
                created_at="2026-12-26T12:00:00Z",
            ),
        ],
    )
    return page, saved_slices


def test_slice_lookup_matches_url_and_slice_id_only(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    _seed_sample_page(db_path)

    slice_repo = SliceRepository(db_path=db_path)
    hit = slice_repo.get_by_url_and_slice_id("https://example.com/annual-report", "s_table_1")
    assert hit is not None
    assert hit.content == "Total assets: 4820 (2024)"

    wrong_url = slice_repo.get_by_url_and_slice_id("https://evil.example/other", "s_table_1")
    assert wrong_url is None

    wrong_slice = slice_repo.get_by_url_and_slice_id("https://example.com/annual-report", "missing")
    assert wrong_slice is None


def test_warnings_are_scoped_to_page_and_requested_slice(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    page, _ = _seed_sample_page(db_path)
    assert page.id is not None

    page_repo = PageRepository(db_path=db_path)
    all_warnings = page_repo.get_warnings(page.id)
    assert len(all_warnings) == 3

    table_warnings = page_repo.get_warnings(page.id, slice_id="s_table_1")
    assert [(w.code, w.slice_id) for w in table_warnings] == [
        ("partial", None),
        ("injection", "s_table_1"),
    ]


def test_save_page_deduplicates_identical_warnings_on_resave(tmp_path: Path) -> None:
    db_path = tmp_path / "dedup.db"
    page, _ = _seed_sample_page(db_path)
    assert page.id is not None

    page_repo = PageRepository(db_path=db_path)
    resaved = page_repo.save_page(
        page,
        warnings=[
            WarningRecord(page_id=page.id, code="partial", detail="Page-level warning."),
            WarningRecord(
                page_id=page.id,
                slice_id="s_table_1",
                code="injection",
                detail="Slice-specific warning for table 1.",
            ),
            WarningRecord(
                page_id=page.id,
                slice_id="s_table_1",
                code="outdated",
                detail="New distinct warning.",
            ),
        ],
    )
    assert resaved.id == page.id
    stored = page_repo.get_warnings(resaved.id)
    assert len(stored) == 4
    assert [(w.code, w.slice_id, w.detail) for w in stored].count(
        ("partial", None, "Page-level warning.")
    ) == 1
    assert [(w.code, w.slice_id, w.detail) for w in stored].count(
        ("injection", "s_table_1", "Slice-specific warning for table 1.")
    ) == 1

