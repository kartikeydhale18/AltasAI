"""SQLite persistence and lookup for extracted page slices."""

from pathlib import Path
import sqlite3

from app.database.db import get_db
from app.models.page import PageRecord
from app.models.slice import SliceRecord
from app.utils.url_utils import canonicalize_url


def _row_to_slice(row: sqlite3.Row) -> SliceRecord:
    return SliceRecord(
        id=row["id"],
        page_id=row["page_id"],
        slice_id=row["slice_id"],
        kind=row["kind"],
        title=row["title"],
        content=row["content"],
        token_estimate=row["token_estimate"],
        structural_path=row["structural_path"],
        ordinal=row["ordinal"],
        content_hash=row["content_hash"],
        created_at=row["created_at"],
        embedding=row["embedding"] if "embedding" in row.keys() else None,
    )


def _row_to_joined_page(row: sqlite3.Row) -> PageRecord:
    return PageRecord(
        id=row["p_id"],
        canonical_url=row["p_canonical_url"],
        original_url=row["p_original_url"],
        title=row["p_title"],
        published_date=row["p_published_date"],
        modified_date=row["p_modified_date"],
        fetched_at=row["p_fetched_at"],
        content_hash=row["p_content_hash"],
        http_status=row["p_http_status"],
        content_type=row["p_content_type"],
        extractor_version=row["p_extractor_version"],
        status=row["p_status"],
    )


class SliceRepository:
    """Store and resolve addressable slices."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path

    def save_slices(self, page_id: int, slices: list[SliceRecord]) -> list[SliceRecord]:
        if not slices:
            return []

        with get_db(self.db_path) as conn:
            for item in slices:
                conn.execute(
                    """
                    INSERT INTO slices (
                        page_id,
                        slice_id,
                        kind,
                        title,
                        content,
                        token_estimate,
                        structural_path,
                        ordinal,
                        content_hash,
                        created_at,
                        embedding
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(slice_id) DO UPDATE SET
                        page_id = excluded.page_id,
                        kind = excluded.kind,
                        title = excluded.title,
                        content = excluded.content,
                        token_estimate = excluded.token_estimate,
                        structural_path = excluded.structural_path,
                        ordinal = excluded.ordinal,
                        content_hash = excluded.content_hash,
                        created_at = excluded.created_at,
                        embedding = COALESCE(excluded.embedding, slices.embedding)
                    """,
                    (
                        page_id,
                        item.slice_id,
                        item.kind,
                        item.title,
                        item.content,
                        item.token_estimate,
                        item.structural_path,
                        item.ordinal,
                        item.content_hash,
                        item.created_at,
                        item.embedding,
                    ),
                )

            ids = [item.slice_id for item in slices]
            placeholders = ",".join("?" for _ in ids)
            rows = conn.execute(
                f"""
                SELECT * FROM slices
                WHERE page_id = ? AND slice_id IN ({placeholders})
                ORDER BY ordinal ASC, id ASC
                """,
                [page_id, *ids],
            ).fetchall()

        return [_row_to_slice(row) for row in rows]

    def list_by_page(self, page_id: int) -> list[SliceRecord]:
        with get_db(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT * FROM slices
                WHERE page_id = ?
                ORDER BY ordinal ASC, id ASC
                """,
                (page_id,),
            ).fetchall()
        return [_row_to_slice(row) for row in rows]

    def get_by_url_and_slice_id(
        self, canonical_url: str, slice_id: str, original_url: str | None = None
    ) -> SliceRecord | None:
        found = self.get_slice_with_page(canonical_url, slice_id, original_url=original_url)
        return found[0] if found else None

    def get_slice_with_page(
        self, canonical_url: str, slice_id: str, original_url: str | None = None
    ) -> tuple[SliceRecord, PageRecord] | None:
        raw_url = (original_url or canonical_url).strip()
        with get_db(self.db_path) as conn:
            alias_row = None
            try:
                alias_row = conn.execute(
                    "SELECT canonical_url FROM url_aliases WHERE requested_url = ? LIMIT 1",
                    (canonical_url,),
                ).fetchone()
            except sqlite3.Error:
                alias_row = None
            aliased_url = alias_row["canonical_url"] if alias_row else canonical_url

            row = conn.execute(
                """
                SELECT
                    s.id,
                    s.page_id,
                    s.slice_id,
                    s.kind,
                    s.title,
                    s.content,
                    s.token_estimate,
                    s.structural_path,
                    s.ordinal,
                    s.content_hash,
                    s.created_at,
                    s.embedding,
                    p.id AS p_id,
                    p.canonical_url AS p_canonical_url,
                    p.original_url AS p_original_url,
                    p.title AS p_title,
                    p.published_date AS p_published_date,
                    p.modified_date AS p_modified_date,
                    p.fetched_at AS p_fetched_at,
                    p.content_hash AS p_content_hash,
                    p.http_status AS p_http_status,
                    p.content_type AS p_content_type,
                    p.extractor_version AS p_extractor_version,
                    p.status AS p_status
                FROM slices s
                INNER JOIN pages p ON s.page_id = p.id
                WHERE s.slice_id = ?
                  AND (p.canonical_url = ? OR p.canonical_url = ? OR p.original_url = ?)
                LIMIT 1
                """,
                (slice_id, canonical_url, aliased_url, raw_url),
            ).fetchone()

            if not row:
                # Handle pages saved with a different <link rel="canonical"> or redirect URL
                # when the requested URL only differs in casing, default port, fragment, or query order.
                fallback = conn.execute(
                    """
                    SELECT
                        s.id,
                        s.page_id,
                        s.slice_id,
                        s.kind,
                        s.title,
                        s.content,
                        s.token_estimate,
                        s.structural_path,
                        s.ordinal,
                        s.content_hash,
                        s.created_at,
                        p.id AS p_id,
                        p.canonical_url AS p_canonical_url,
                        p.original_url AS p_original_url,
                        p.title AS p_title,
                        p.published_date AS p_published_date,
                        p.modified_date AS p_modified_date,
                        p.fetched_at AS p_fetched_at,
                        p.content_hash AS p_content_hash,
                        p.http_status AS p_http_status,
                        p.content_type AS p_content_type,
                        p.extractor_version AS p_extractor_version,
                        p.status AS p_status
                    FROM slices s
                    INNER JOIN pages p ON s.page_id = p.id
                    WHERE s.slice_id = ?
                    LIMIT 1
                    """,
                    (slice_id,),
                ).fetchone()
                if fallback:
                    try:
                        stored_orig = canonicalize_url(fallback["p_original_url"])
                    except ValueError:
                        stored_orig = ""
                    if stored_orig == canonical_url:
                        row = fallback

        if not row:
            return None
        return _row_to_slice(row), _row_to_joined_page(row)
