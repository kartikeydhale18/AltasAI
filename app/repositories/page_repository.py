"""SQLite persistence for fetched pages and inspection warnings."""

from pathlib import Path
import sqlite3

from app.database.db import get_db
from app.models.page import PageRecord
from app.models.warning import WarningRecord
from app.utils.url_utils import canonicalize_url


def _row_to_page(row: sqlite3.Row) -> PageRecord:
    return PageRecord(
        id=row["id"],
        canonical_url=row["canonical_url"],
        original_url=row["original_url"],
        title=row["title"],
        published_date=row["published_date"],
        modified_date=row["modified_date"],
        fetched_at=row["fetched_at"],
        content_hash=row["content_hash"],
        http_status=row["http_status"],
        content_type=row["content_type"],
        extractor_version=row["extractor_version"],
        status=row["status"],
    )


def _row_to_warning(row: sqlite3.Row) -> WarningRecord:
    return WarningRecord(
        id=row["id"],
        page_id=row["page_id"],
        slice_id=row["slice_id"],
        code=row["code"],
        detail=row["detail"],
    )


def _insert_warnings_dedup(
    conn: sqlite3.Connection,
    page_id: int,
    warnings: list[WarningRecord],
) -> None:
    for warning in warnings:
        detail = warning.detail[:300]
        exists = conn.execute(
            """
            SELECT 1 FROM warnings
            WHERE page_id = ?
              AND slice_id IS ?
              AND code = ?
              AND detail = ?
            LIMIT 1
            """,
            (page_id, warning.slice_id, warning.code, detail),
        ).fetchone()
        if not exists:
            conn.execute(
                """
                INSERT INTO warnings (page_id, slice_id, code, detail)
                VALUES (?, ?, ?, ?)
                """,
                (page_id, warning.slice_id, warning.code, detail),
            )


class PageRepository:
    """Store page versions and their warning records."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path

    def get_by_id(self, page_id: int) -> PageRecord | None:
        with get_db(self.db_path) as conn:
            row = conn.execute(
                "SELECT * FROM pages WHERE id = ?",
                (page_id,),
            ).fetchone()
        return _row_to_page(row) if row else None

    def get_latest_by_url(self, canonical_url: str) -> PageRecord | None:
        with get_db(self.db_path) as conn:
            row = conn.execute(
                """
                SELECT * FROM pages
                WHERE canonical_url = ?
                ORDER BY fetched_at DESC, id DESC
                LIMIT 1
                """,
                (canonical_url,),
            ).fetchone()
        return _row_to_page(row) if row else None

    def save_page(
        self,
        page: PageRecord,
        warnings: list[WarningRecord] | None = None,
    ) -> PageRecord:
        with get_db(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")  # Serialize the version lookup and insert.
            existing = conn.execute(
                """
                SELECT * FROM pages
                WHERE canonical_url = ? AND content_hash = ?
                """,
                (page.canonical_url, page.content_hash),
            ).fetchone()

            if existing:
                page_id = int(existing["id"])
                # Keep earlier redirect URLs valid for this exact page version.
                if existing["original_url"] != page.original_url:
                    previous = canonicalize_url(existing["original_url"])
                    if previous != page.canonical_url:
                        conn.execute(
                            "INSERT OR IGNORE INTO page_aliases (page_id, url) VALUES (?, ?)",
                            (page_id, previous),
                        )
                conn.execute(
                    """
                    UPDATE pages
                    SET original_url = ?,
                        title = ?,
                        published_date = ?,
                        modified_date = ?,
                        fetched_at = ?,
                        http_status = ?,
                        content_type = ?,
                        extractor_version = ?,
                        status = ?
                    WHERE id = ?
                    """,
                    (
                        page.original_url,
                        page.title,
                        page.published_date,
                        page.modified_date,
                        page.fetched_at,
                        page.http_status,
                        page.content_type,
                        page.extractor_version,
                        page.status,
                        page_id,
                    ),
                )
            else:
                cursor = conn.execute(
                    """
                    INSERT INTO pages (
                        canonical_url,
                        original_url,
                        title,
                        published_date,
                        modified_date,
                        fetched_at,
                        content_hash,
                        http_status,
                        content_type,
                        extractor_version,
                        status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        page.canonical_url,
                        page.original_url,
                        page.title,
                        page.published_date,
                        page.modified_date,
                        page.fetched_at,
                        page.content_hash,
                        page.http_status,
                        page.content_type,
                        page.extractor_version,
                        page.status,
                    ),
                )
                page_id = int(cursor.lastrowid)

            if warnings:
                _insert_warnings_dedup(conn, page_id, warnings)

            saved = conn.execute("SELECT * FROM pages WHERE id = ?", (page_id,)).fetchone()
        return _row_to_page(saved)

    def save_warnings(self, page_id: int, warnings: list[WarningRecord]) -> None:
        if not warnings:
            return
        with get_db(self.db_path) as conn:
            _insert_warnings_dedup(conn, page_id, warnings)

    def get_warnings(self, page_id: int, slice_id: str | None = None) -> list[WarningRecord]:
        with get_db(self.db_path) as conn:
            if slice_id is None:
                rows = conn.execute(
                    "SELECT * FROM warnings WHERE page_id = ? ORDER BY id ASC",
                    (page_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM warnings
                    WHERE page_id = ? AND (slice_id IS NULL OR slice_id = ?)
                    ORDER BY id ASC
                    """,
                    (page_id, slice_id),
                ).fetchall()
        return [_row_to_warning(row) for row in rows]
