"""SQLite persistence for fetched pages and inspection warnings."""

from app.database.db import get_db
from app.models.page import PageRecord
from app.models.warning import WarningRecord


def _page(row) -> PageRecord:
    return PageRecord(
        id=row["id"], canonical_url=row["canonical_url"], original_url=row["original_url"],
        title=row["title"], fetched_at=row["fetched_at"], content_hash=row["content_hash"],
        extractor_version=row["extractor_version"], published_date=row["published_date"],
        modified_date=row["modified_date"], http_status=row["http_status"],
        content_type=row["content_type"], status=row["status"],
    )


class PageRepository:
    """Store page versions and their warning records."""

    def get_latest_by_url(self, canonical_url: str) -> PageRecord | None:
        with get_db() as conn:
            row = conn.execute("SELECT * FROM pages WHERE canonical_url=? ORDER BY id DESC LIMIT 1", (canonical_url,)).fetchone()
        return _page(row) if row else None

    def save_page(self, page: PageRecord, warnings: list[WarningRecord] | None = None) -> PageRecord:
        with get_db() as conn:
            conn.execute(
                """INSERT OR IGNORE INTO pages
                (canonical_url, original_url, title, published_date, modified_date, fetched_at,
                 content_hash, http_status, content_type, extractor_version, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (page.canonical_url, page.original_url, page.title, page.published_date, page.modified_date,
                 page.fetched_at, page.content_hash, page.http_status, page.content_type, page.extractor_version, page.status),
            )
            row = conn.execute("SELECT * FROM pages WHERE canonical_url=? AND content_hash=?", (page.canonical_url, page.content_hash)).fetchone()
            saved = _page(row)
            for warning in warnings or []:
                conn.execute("INSERT INTO warnings(page_id, slice_id, code, detail) VALUES (?, ?, ?, ?)", (saved.id, warning.slice_id, warning.code, warning.detail[:300]))
        return saved

    def save_warnings(self, page_id: int, warnings: list[WarningRecord]) -> None:
        with get_db() as conn:
            conn.executemany(
                "INSERT INTO warnings(page_id, slice_id, code, detail) VALUES (?, ?, ?, ?)",
                [(page_id, warning.slice_id, warning.code, warning.detail[:300]) for warning in warnings],
            )

    def get_warnings(self, page_id: int, slice_id: str | None = None) -> list[WarningRecord]:
        with get_db() as conn:
            if slice_id is None:
                rows = conn.execute("SELECT * FROM warnings WHERE page_id=? ORDER BY id", (page_id,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM warnings WHERE page_id=? AND (slice_id IS NULL OR slice_id=?) ORDER BY id", (page_id, slice_id)).fetchall()
        return [WarningRecord(page_id=row["page_id"], slice_id=row["slice_id"], code=row["code"], detail=row["detail"], id=row["id"]) for row in rows]
