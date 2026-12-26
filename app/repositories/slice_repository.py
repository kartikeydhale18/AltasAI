"""SQLite persistence and lookup for extracted page slices."""

from app.database.db import get_db
from app.models.slice import SliceRecord


def _slice(row) -> SliceRecord:
    return SliceRecord(
        id=row["id"], page_id=row["page_id"], slice_id=row["slice_id"], kind=row["kind"],
        title=row["title"], content=row["content"], token_estimate=row["token_estimate"],
        content_hash=row["content_hash"], created_at=row["created_at"],
        structural_path=row["structural_path"], ordinal=row["ordinal"],
    )


class SliceRepository:
    """Store and resolve addressable slices."""

    def save_slices(self, page_id: int, slices: list[SliceRecord]) -> list[SliceRecord]:
        if not slices:
            return []
        with get_db() as conn:
            for item in slices:
                conn.execute(
                    """INSERT OR IGNORE INTO slices
                    (page_id, slice_id, kind, title, content, token_estimate, structural_path, ordinal, content_hash, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (page_id, item.slice_id, item.kind, item.title, item.content, item.token_estimate,
                     item.structural_path, item.ordinal, item.content_hash, item.created_at),
                )
            ids = [item.slice_id for item in slices]
            placeholders = ",".join("?" for _ in ids)
            rows = conn.execute(f"SELECT * FROM slices WHERE page_id=? AND slice_id IN ({placeholders}) ORDER BY ordinal", [page_id, *ids]).fetchall()
        return [_slice(row) for row in rows]

    def list_by_page(self, page_id: int) -> list[SliceRecord]:
        with get_db() as conn:
            rows = conn.execute("SELECT * FROM slices WHERE page_id=? ORDER BY ordinal", (page_id,)).fetchall()
        return [_slice(row) for row in rows]

    def get_by_url_and_slice_id(self, canonical_url: str, slice_id: str) -> SliceRecord | None:
        with get_db() as conn:
            row = conn.execute(
                "SELECT s.* FROM slices s JOIN pages p ON p.id=s.page_id WHERE p.canonical_url=? AND s.slice_id=?",
                (canonical_url, slice_id),
            ).fetchone()
        return _slice(row) if row else None
