"""SQLite persistence for /find snippets and URL redirect aliases."""

from pathlib import Path
import sqlite3
import time

from app.database.db import get_db


class SnippetRepository:
    """Store /find snippets for 403/502 fallback and requested->canonical URL aliases."""

    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path

    def save_snippets(self, items: list[tuple[str, str, str, str | None]]) -> None:
        """Persist (normalized_url, title, snippet, published_date) rows from /find."""
        if not items:
            return
        now = time.time()
        try:
            with get_db(self.db_path) as conn:
                for url, title, snippet, published_date in items:
                    if not url or not snippet:
                        continue
                    conn.execute(
                        """
                        INSERT INTO search_snippets (url, title, snippet, published_date, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(url) DO UPDATE SET
                            title = excluded.title,
                            snippet = excluded.snippet,
                            published_date = COALESCE(excluded.published_date, search_snippets.published_date),
                            updated_at = excluded.updated_at
                        """,
                        (url, title, snippet, published_date, now),
                    )
        except sqlite3.Error:
            pass

    def get_snippet(self, url: str) -> tuple[str, str, str | None] | None:
        """Return (title, snippet, published_date) for a normalized URL if cached."""
        try:
            with get_db(self.db_path) as conn:
                row = conn.execute(
                    "SELECT title, snippet, published_date FROM search_snippets WHERE url = ? LIMIT 1",
                    (url,),
                ).fetchone()
            if row and row["snippet"]:
                return (row["title"] or "", row["snippet"], row["published_date"])
        except sqlite3.Error:
            return None
        return None

    def save_alias(self, requested_url: str, canonical_url: str) -> None:
        if not requested_url or not canonical_url:
            return
        try:
            with get_db(self.db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO url_aliases (requested_url, canonical_url)
                    VALUES (?, ?)
                    ON CONFLICT(requested_url) DO UPDATE SET
                        canonical_url = excluded.canonical_url
                    """,
                    (requested_url, canonical_url),
                )
        except sqlite3.Error:
            pass

    def resolve_alias(self, requested_url: str) -> str | None:
        try:
            with get_db(self.db_path) as conn:
                row = conn.execute(
                    "SELECT canonical_url FROM url_aliases WHERE requested_url = ? LIMIT 1",
                    (requested_url,),
                ).fetchone()
            return row["canonical_url"] if row else None
        except sqlite3.Error:
            return None
