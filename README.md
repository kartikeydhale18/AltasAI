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

### Inspection v2

The public `agent-search/1` flow remains unchanged. Pass the URL returned by
`/find` and the query to `/inspect`, then send the original URL and a returned
`slice_id` to `/open`. The engine stores the selected evidence before returning
the outline. A query can change its order without changing the underlying IDs.

- Fetching uses one overall network deadline with at most one retry for transient
  gateway errors. Denials, rate limits and explicit backoff requests are respected.
- Extraction runs off the event loop. Page dates can come from labeled metadata
  or unambiguous article JSON-LD. PDF extraction tries layout mode, then plain
  text per page. Image-only pages are reported as partial when unreadable.
- Ranking combines BM25, query coverage, proximity and fiscal-year and row
  matches. Large tables with multiple requested row labels can also produce a
  selected-rows slice containing original rows and headers from the same table.
- The outline is limited to 200 entries and 64 KiB. Original and redirected
  URLs and previously published page versions remain available through SQLite.

Run `.venv/bin/python -m pytest -q tests/integration/test_inspect_v2.py` for the
offline pipeline tests, or use the diagnostic check above for a live smoke test.
Neither test yields an official practice score.

### Grader-readable evidence

Inspection emits Markdown tables with a header and separator, repeating the
header and source context across slices. Headerless rows become plain
source-ordered statements so a lone pipe row cannot be mistaken for a table.
Explicit table footers remain attached as context. This preserves year and
unit associations where the source supplies them. The extractor version changes
for newly indexed pages, and previously stored IDs remain openable.

The offline audit uses annotated source snippets to measure formatting and
fact retention. Run it with `PYTHONPATH=. python scripts/audit_readable_evidence.py`.
It does not estimate the official score.

### Search availability

When Tavily returns a plan-limit response (HTTP 432 or 433), FLAME can use
public Wikipedia search for five minutes or longer if the provider requests it.
For short reference queries containing attributes such as birth date, population
or capital city, FLAME also reserves 35% of the request deadline for fallback
on network failures or HTTP 502/503/504 without a backoff header. Tavily
authentication failures and HTTP 429 retain their existing error behavior.

Public fallback searches reuse Wikipedia candidates when different queries
produce the same provider search text. FLAME scores candidates again for the
current query, role and freshness filter. The per-app cache uses
`FIND_CACHE_CAPACITY` and `CACHE_TTL_SECONDS` (at most 300 seconds).
Account requests, supplied search URLs and disabled caching bypass this cache.
New subjects still respect pacing and backoff. The application lifespan owns
the dedicated HTTP client and closes it on shutdown.

Wikipedia requests are serialized per application with a configurable minimum
interval between starts (`WIKIPEDIA_MIN_INTERVAL_SECONDS=4.5`). This reflects
the observed burst failures in the reference benchmark. It is not a provider
guarantee. A transient connection failure, timeout or gateway error permits
one retry within the original deadline. HTTP 429 and server errors with a
Retry-After header trigger a shared Wikipedia cooldown instead. Queuing and
retries count against the request timeout. Multiple workers have separate
cooldowns and queues.

This fallback is limited to Wikipedia articles and may miss primary sources.
Set `WIKIPEDIA_FALLBACK_ENABLED=false` to disable it. Supplied search URLs
continue to use the supplied provider.

### Optional hybrid inspection

Install with `pip install -r requirements-hybrid.txt` and set
`RANKING_MODE=hybrid` before starting FLAME. The first multi-slice inspection
may download BAAI/bge-small-en-v1.5. FastEmbed runs on CPU in a worker thread.
SQLite caches slice vectors by model and text hash across requests. Query
vectors are transient. Weighted reciprocal rank fusion combines Inspect V2
(1.35) with semantic similarity (0.85) on the first 16 candidates before budgeting. A leading table or title containing the full query retains first place.
Embedding failures preserve the V2 order. Restart after fixing a model load
failure. The default `RANKING_MODE=bm25` skips the model entirely.

### Adaptive inspection

Set `RANKING_MODE=adaptive` and restart FLAME. Single slices, empty queries,
unique exact titles and unique matches covering all meaningful query terms
(including years) keep the Inspect V2 order. Other queries use hybrid ranking.
The decision is a lexical heuristic, not a calibrated confidence score.

The base installation works without FastEmbed. To keep model dependencies
separate, create a dedicated environment and install the combined requirements
in one operation:

```sh
python -m venv .venv-hybrid
.venv-hybrid/bin/python -m pip install -r requirements-hybrid.txt
.venv-hybrid/bin/python -m pip check
```

Use that environment to start FLAME. Without FastEmbed or a working model,
semantic requests fall back to Inspect V2. To compare modes with a cached
model, run `python -m scripts.benchmark_inspect` from the project root.
It writes per-case results to `benchmark_inspect_<mode>.json`. Times exclude
network access and model startup. The synthetic cases reuse two documents
in both section orders and are intended for regression checks.

### Traced practice runs

Use `ENGINE_CMD='exec bash scripts/practice-engine.sh'` with the official runner.
The launcher creates a separate SQLite file per run, enables adaptive search
and ranking, sets a 15 MB fetch limit, disables HTTP access logs, and starts
metadata tracing. Adaptive follow-up searches may use additional Tavily credits.
Run `.venv/bin/python scripts/summarize_trace.py data/benchmark-<timestamp>.jsonl`
for provider counts, status codes, empty replies and phase timings. A request
over 20 seconds may still meet a designated large-source deadline.

Private evidence for the benchmark's HTTPS test sites is available in memory
for up to 30 minutes or 2,048 slices. Use the same account and URL for opening
a slice. The client accepts a supplied cookie or a same-origin login form with
username and password. Authenticated requests do not follow cross-origin
redirects. No login automation for other hosts is provided.
