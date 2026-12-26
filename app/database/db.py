from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
import sqlite3

from app.config import get_settings

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_url TEXT NOT NULL,
    original_url TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    published_date TEXT,
    modified_date TEXT,
    fetched_at TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    http_status INTEGER,
    content_type TEXT,
    extractor_version TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'success',
    UNIQUE(canonical_url, content_hash)
);

CREATE TABLE IF NOT EXISTS slices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL,
    slice_id TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    token_estimate INTEGER NOT NULL DEFAULT 0,
    structural_path TEXT,
    ordinal INTEGER NOT NULL DEFAULT 0,
    content_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    embedding BLOB,
    FOREIGN KEY(page_id) REFERENCES pages(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS search_snippets (
    url TEXT PRIMARY KEY,
    title TEXT,
    snippet TEXT,
    published_date TEXT,
    updated_at REAL
);

CREATE TABLE IF NOT EXISTS url_aliases (
    requested_url TEXT PRIMARY KEY,
    canonical_url TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pages_canonical_url
    ON pages(canonical_url);

CREATE INDEX IF NOT EXISTS idx_slices_page_id
    ON slices(page_id);

CREATE INDEX IF NOT EXISTS idx_slices_slice_id
    ON slices(slice_id);

CREATE TABLE IF NOT EXISTS warnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL,
    slice_id TEXT,
    code TEXT NOT NULL,
    detail TEXT NOT NULL,
    FOREIGN KEY(page_id) REFERENCES pages(id) ON DELETE CASCADE
);
"""


def resolve_sqlite_path(database_url: str | None = None) -> Path:
    """Convert a sqlite:/// URL into a local filesystem Path."""
    url = database_url or get_settings().database_url
    if url.startswith("sqlite:///"):
        raw_path = url.removeprefix("sqlite:///")
    elif url.startswith("sqlite://"):
        raw_path = url.removeprefix("sqlite://")
    else:
        raise ValueError(f"Unsupported database URL for SQLite backend: {url}")
    return Path(raw_path)


def create_connection(db_path: Path | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys enabled."""
    target = db_path or resolve_sqlite_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def get_db(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Provide a transactional SQLite connection."""
    conn = create_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path | None = None) -> None:
    """Create database tables and indexes if they do not exist."""
    with get_db(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(slices)").fetchall()
        }
        if "embedding" not in cols:
            conn.execute("ALTER TABLE slices ADD COLUMN embedding BLOB")
