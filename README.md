# Agent-Oriented Web Retrieval Middleware

MVP implementation scaffold for the `agent-search/1` benchmark contract, built as a modular FastAPI monolith (see [PRD.md](./PRD.md)).

## API Endpoints

All endpoints use `POST`, `application/json`, and require `"contract": "agent-search/1"`:

- `POST /find` — discover and rank relevant web sources (max 10 results, 64 KiB limit)
- `POST /inspect` — fetch/parse a webpage into addressable slices (max 200 slices, 64 KiB limit)
- `POST /open` — retrieve the exact stored content for a slice ID (256 KiB limit)

`/inspect` accepts HTML, XML, plain text, Markdown, and text-based PDFs. Scanned PDFs without embedded text return a partial extraction warning. The download limit is 15 MB. Set `USER_AGENT` to an identifying project string with a real team contact email when fetching services such as SEC EDGAR that require one.

Default local URL: `http://127.0.0.1:8787`

## Tech Stack (MVP)

- **API / Server:** FastAPI + Uvicorn
- **HTTP Client:** HTTPX
- **Parsing & Extraction:** BeautifulSoup4 + lxml + Trafilatura + pypdf
- **Ranking:** `rank-bm25` (behind `SliceRanker` interface for future hybrid retrieval)
- **Persistence & Cache:** SQLite (`PRAGMA foreign_keys = ON`)
- **Config:** `pydantic-settings` + `python-dotenv`
- **Testing:** `pytest`

## Quick Start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Add TAVILY_API_KEY in .env (do not commit .env)

uvicorn app.main:app --host 127.0.0.1 --port 8787 --reload
```

Run tests:

```bash
pytest
```

## Parallel Branch Workflow

Create your branch from `main` after this base structure is pushed:

- **Member 1 — Search & Ranking (`feat/search-ranking`)**
  - `app/api/routes/find.py`
  - `app/services/search_service.py`
  - `app/services/ranking_service.py`
  - `app/providers/search/` (`base.py`, `tavily.py`, `supplied_url.py`)
  - `app/providers/ranking/` (`base.py`, `bm25.py`)
  - Unit & contract tests for search/ranking

- **Member 2 — Fetch, Extraction & Slicing (`feat/inspect-slicing`)**
  - `app/api/routes/inspect.py`
  - `app/services/inspection_service.py`
  - `app/services/fetch_service.py`
  - `app/services/extraction_service.py`
  - `app/services/slicing_service.py`
  - `app/utils/` (`url_utils.py`, `hashing.py`, `dates.py`, `token_estimator.py`, `security.py`)
  - Unit & extraction tests

- **Member 3 — Schemas, Persistence, Retrieval & Integration (`feat/storage-open`)**
  - `app/schemas/` (contract owner — coordinate before changing!)
  - `app/database/db.py` & `app/database/migrations/`
  - `app/repositories/` (`page_repository.py`, `slice_repository.py`)
  - `app/services/cache_service.py`
  - `app/services/retrieval_service.py`
  - `app/api/routes/open.py`
  - Integration tests & benchmark smoke test

### Integration Rule

Keep public request/response schemas in `app/schemas/` frozen unless all teammates agree. Never commit `.env` or SQLite database files.

### Local benchmark diagnostics

Run a live check from the project directory with the virtual environment installed.

```bash
FLAME_TRACE=1 MODE=check QUERY="AWS Lambda pricing" \
  ENGINE_CMD='.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT"' \
  bash run-benchmark.sh
```

For practice runs, prefix the usual runner command with `FLAME_TRACE=1`. Tracing
defaults to off. Each engine process writes a private `data/benchmark-*.jsonl`
file. Each line records one engine request, HTTP status, elapsed milliseconds
and response bytes. Match a ranked `results` entry to an inspection's `url`,
then an `outline` entry to an open request's `slice_id`. Check for empty lists,
warning codes, errors or zero `content_chars`. Identifiers only match within
one process. The trace omits raw queries, URLs, credentials and evidence text.
It cannot show which facts the remote grader expected or whether a task passed.
