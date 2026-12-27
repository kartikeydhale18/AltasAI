# Agent-Oriented Web Retrieval Middleware (`feat/adaptive-hybrid-v2`)

## 1. Executive Overview

This repository implements an **Agent-Oriented Web Retrieval Middleware** designed for **Hack the Flame 2.0** under the `agent-search/1` HTTP contract. Instead of forcing an AI agent to download entire 40,000-token web pages, guess which link is trustworthy or current, or get hijacked by hidden prompt-injection text, the middleware exposes a clean three-step retrieval pipeline:

1. **`POST /find`** — Discovers, filters, scores, and ranks candidate URLs with explicit publication/modification dates, trust scores, and concise justification strings (`why`), tailored to the caller's `role` and `freshness` constraints.
2. **`POST /inspect`** — Safely fetches a target URL, strips hidden CSS/DOM prompt-injection payloads, extracts structured sections/tables/charts, ranks those slices using an **Adaptive Hybrid** engine (`BM25Plus` + optional `FastEmbed` semantic reranking), persists them in SQLite, and returns a compact, byte-budgeted outline (`slice_id`, `kind`, `title`, `tokens`) plus structured `warnings`.
3. **`POST /open`** — Retrieves the exact persisted slice content from SQLite by `(url, slice_id)` without re-fetching the origin page, returning deterministic `content`, `date`, and `warnings` within the 256 KiB response budget.

An interactive testing dashboard is also served at **`GET /ui`** so developers and judges can visually trace `/find` -> `/inspect` -> `/open` in real time.

### Core Goals of the `feat/adaptive-hybrid-v2` Branch

The `feat/adaptive-hybrid-v2` branch integrates three major engineering evolutions into a unified system:

1. **Inspect V2 Pipeline (`app/services/inspection_service.py`):**
   - Moves CPU-bound HTML/PDF extraction, table evidence construction, ranking, and SQLite persistence into `asyncio.to_thread(self._process, ...)` so concurrent `/find` and `/open` requests are never stalled.
   - Adds static CSS visibility analysis (`tinycss2`) to strip hidden prompt-injection text (`display:none`, `visibility:hidden`, `visibility:collapse`) before slicing.
   - Adds `comparison_tables()` to build bounded, source-ordered selected-row table views when a large table spans multiple queried entities.
2. **Adaptive Hybrid Ranking (`app/services/ranking_service.py` + `app/services/hybrid.py`):**
   - Combines fast lexical/structural scoring (`BM25Plus`, proximity clustering, factual prose numbers, biographical dates, readable Markdown table support) with optional `FastEmbed` (`BAAI/bge-small-en-v1.5`) semantic reranking and Reciprocal Rank Fusion (RRF).
   - Routes **only ambiguous queries** to semantic inference when `RANKING_MODE=adaptive`, avoiding unnecessary CPU embedding overhead on clear lexical hits.
   - Caches slice embeddings in SQLite (`slice_embeddings`) by SHA-256 digest and uses `batch_size=2` in `adaptive` mode to prevent padding short passages to long ones on CPU.
3. **Public Wikipedia Reference Fallback (`app/providers/search/wikipedia.py`):**
   - Handles factual/reference attribute queries (birth date, death date, population, revenue, release date, founding date, capital city, atomic number, author) when primary search quota is exhausted or for reference lookups, with subject extraction, exact/qualified title bonuses, and request pacing (`wikipedia_min_interval_seconds`).

---

## 2. Branch & Recent Commit Lineage

At the time of this document, the repository is on branch **`feat/adaptive-hybrid-v2`** tracking **`origin/feat/adaptive-hybrid-v2`**.

| Commit | Summary |
| :--- | :--- |
| `69fe945` | Reuse public Wikipedia candidates and connections while preserving per-query scoring and backoff |
| `c31ebcb` | Reduce adaptive CPU padding with small FastEmbed batches while retaining all candidates |
| `37dd07a` | Prefer subject articles for Wikipedia reference searches and preserve language qualifiers |
| `9b5deb4` | Pace Wikipedia fallback and recover transient reference search failures within the find deadline |
| `39f7a04` | Route ambiguous Inspect V2 queries to optional hybrid ranking and benchmark all three modes |

---

## 3. Technology Stack & Dependencies

Defined in `requirements.txt`:

| Package | Role in Project |
| :--- | :--- |
| `fastapi` | Web framework, dependency injection, OpenAPI schema, lifespan hooks |
| `uvicorn[standard]` | ASGI server running `app.main:app` |
| `httpx` | Bounded async HTTP client for Tavily, Wikipedia, and target page fetching |
| `beautifulsoup4` | HTML/XML DOM parsing and tree traversal |
| `lxml` | Fast HTML/XML parser backend for BeautifulSoup |
| `trafilatura` | Fallback article text extraction when structural DOM extraction is sparse |
| `pypdf` | PDF text extraction |
| `fonttools` | Font encoding support used during PDF parsing |
| `rank-bm25` | `BM25Plus` lexical scoring in Stage 1 slice ranking and `/find` lexical scoring |
| `pydantic-settings` | Typed environment/dotenv configuration (`Settings` in `app/config.py`) |
| `python-dotenv` | `.env` file loading |
| `pytest` | Unit, contract, integration, and benchmark test runner |
| `tinycss2>=1.3,<2` | Static CSS stylesheet & inline style parser for `visibility.py` |
| `numpy` | Float32 embedding vector storage and dot-product cosine similarity in `hybrid.py` |
| `fastembed` *(optional/lazy)* | Lazy-loaded `BAAI/bge-small-en-v1.5` ONNX embedder used by `app/services/hybrid.py` when `RANKING_MODE` is `hybrid` or `adaptive` |

> **Environment Note:** Ensure `.venv/bin/pip install -r requirements.txt` is run after switching to `feat/adaptive-hybrid-v2` so `tinycss2>=1.3,<2` and `numpy` are installed in the active virtual environment.

---

## 4. High-Level System Architecture

```mermaid
flowchart TD
    Agent["AI Agent / Client / Web UI"] -->|POST /find| FindRoute["app/api/routes/find.py"]
    Agent -->|POST /inspect| InspectRoute["app/api/routes/inspect.py"]
    Agent -->|POST /open| OpenRoute["app/api/routes/open.py"]
    Agent -->|GET /ui| UIRoute["app/api/routes/ui.py"]

    FindRoute --> SearchSvc["SearchService"]
    SearchSvc --> Tavily["TavilySearchProvider"]
    SearchSvc --> Wiki["WikipediaSearchProvider"]
    SearchSvc --> Supplied["SuppliedSearchURLProvider"]
    SearchSvc --> Scoring["search_scoring / search_trust / search_intent / search_constraints"]

    InspectRoute --> InspectSvc["InspectionService"]
    InspectSvc --> FetchSvc["FetchService + SSRF Guard"]
    InspectSvc --> ExtractSvc["ExtractionService + tinycss2 visibility"]
    ExtractSvc --> TableEv["comparison_tables()"]
    InspectSvc --> SliceSvc["SlicingService"]
    InspectSvc --> RankSvc["RankingService (BM25Plus)"]
    RankSvc --> Gate{"needs_semantic_ranking?"}
    Gate -->|Yes| Hybrid["hybrid.rerank (FastEmbed + RRF)"]
    Gate -->|No| Persist["PageRepository + SliceRepository"]
    Hybrid --> Persist
    Persist --> SQLite[(SQLite DB)]

    OpenRoute --> RetrievalSvc["RetrievalService"]
    RetrievalSvc --> SliceRepo["SliceRepository + PageRepository"]
    SliceRepo --> SQLite
```

### Design Principles

1. **Strict Contract Boundaries:**
   - All request and response payloads conform to Pydantic v2 models under `app/schemas/` with explicit byte limits (`MAX_FIND_RESPONSE_BYTES`, `MAX_INSPECT_RESPONSE_BYTES`, `MAX_OPEN_RESPONSE_BYTES`) and item limits (`MAX_FIND_RESULTS = 10`, `MAX_INSPECT_SLICES = 200`).
2. **Zero Raw-Page Re-Fetching on `/open`:**
   - `/inspect` persists both the canonicalized page metadata and every selected slice in SQLite. `/open` reads strictly from SQLite, guaranteeing sub-20ms deterministic slice retrieval and exact slice consistency.
3. **SSRF & Untrusted-Content Defense:**
   - Every outbound URL and redirect hop is validated before network I/O.
   - Hidden CSS elements (`display:none`, `visibility:hidden`, `visibility:collapse`) are parsed statically via `tinycss2` and decomposed before slice generation.
4. **Non-Blocking Event Loop:**
   - Network I/O (`httpx`) runs asynchronously, while CPU-heavy parsing, table extraction, BM25/FastEmbed ranking, and SQLite commits run in worker threads (`asyncio.to_thread`).
5. **Graceful Degradation:**
   - If `fastembed` is unavailable or raises an exception during `hybrid.rerank`, the system logs the exception and cleanly falls back to Inspect V2 lexical ranking without failing `/inspect`.

---

## 5. Complete Directory & Module Inventory

### `app/` Application Package

- `app/__init__.py` — Package marker.
- `app/main.py` — FastAPI application factory (`create_app`), `lifespan` initializing SQLite via `init_db()`, error handler registration, router mounting (`/find`, `/inspect`, `/open`, `/ui`), and `redirect_slashes=False`.
- `app/config.py` — `Settings(BaseSettings)` and cached `get_settings()` loader.
- `app/exceptions.py` — Domain `AppError` exception carrying `code`, `message`, and HTTP `status_code`.
- `app/benchmark_trace.py` — Opt-in ASGI middleware (`BenchmarkTrace`) writing privacy-preserving JSONL telemetry to `data/benchmark-<ns>.jsonl`.

#### `app/api/`
- `app/api/dependencies.py` — FastAPI dependency providers (`get_search_service`, `get_inspection_service`, `get_retrieval_service`).
- `app/api/error_handlers.py` — Unified JSON error formatter mapping `AppError`, validation errors, and unhandled exceptions to `{ "error": { "code": ..., "message": ... } }`.
- `app/api/routes/find.py` — `POST /find` route handler.
- `app/api/routes/inspect.py` — `POST /inspect` route handler.
- `app/api/routes/open.py` — `POST /open` route handler.
- `app/api/routes/ui.py` — `GET /ui` route handler serving `app/ui/index.html`.

#### `app/schemas/`
- `app/schemas/common.py` — Shared constants (`CONTRACT_NAME = "agent-search/1"`, `MAX_FIND_RESULTS = 10`, `MAX_INSPECT_SLICES = 200`, byte budgets), literals (`ContractName`, `SliceKind`, `WarningCode`, `ErrorCode`), `AccountInfo`, `WarningOut`, and URL/ISO-date validators.
- `app/schemas/find.py` — `FreshnessFilter`, `SearchSource`, `FindRequest`, `FindResult`, `FindResponse`.
- `app/schemas/inspect.py` — `InspectRequest`, `SliceOutline`, `InspectResponse`.
- `app/schemas/open.py` — `OpenRequest`, `OpenResponse`.

#### `app/database/` & `app/models/` & `app/repositories/`
- `app/database/db.py` — SQLite connection factory (`PRAGMA foreign_keys = ON`), `get_db()` transactional context manager, `SCHEMA_SQL`, and `init_db()`.
- `app/models/page.py` — `PageRecord` dataclass.
- `app/models/slice.py` — `SliceRecord` dataclass.
- `app/models/warning.py` — `WarningRecord` dataclass.
- `app/repositories/page_repository.py` — CRUD for `pages`, `page_aliases`, and `warnings`.
- `app/repositories/slice_repository.py` — Persistence and lookup for `slices`, joining `pages` and resolving URL aliases.

#### `app/providers/`
- `app/providers/search/base.py` — `RawSearchResult` dataclass and search provider protocol.
- `app/providers/search/tavily.py` — `TavilySearchProvider` with domain scoping, adaptive follow-ups, C++ reference batching, and cooldown handling.
- `app/providers/search/wikipedia.py` — `WikipediaSearchProvider` for reference/attribute queries and quota fallback.
- `app/providers/search/supplied_url.py` — `SuppliedSearchURLProvider` for benchmark/local `source.search_url` HTML/JSON search endpoints.
- `app/providers/search/adaptive.py` — Adaptive follow-up query generator (`followup_query`, `strong_candidate`, `repeated_hosts`).
- `app/providers/search/common.py` — Shared result parsing, bounded body reader, and URL/IP safety checks.
- `app/providers/search/cooldown.py` — `ProviderCooldown` and `Retry-After` backoff helper.
- `app/providers/search/cpp.py` — C++ vector/reference domain & topic helpers (`DOMAINS`, `vector_topics`, `reference_topic`).
- `app/providers/ranking/base.py` — `SliceRanker` protocol/base interface.
- `app/providers/ranking/bm25.py` — Legacy/provider BM25 ranker wrapper.

#### `app/services/`
- `app/services/search_service.py` — Orchestrates `/find` provider selection, scoring, diversity selection, and byte-budget fitting.
- `app/services/search_scoring.py` — Lexical BM25 scoring, freshness decay, version-subdomain demotion, and candidate scoring.
- `app/services/search_trust.py` — Source trust assessment (`assess_source`) detecting official docs, institutions, promotional/affiliate signals, and spam hosts.
- `app/services/search_intent.py` — Query tokenization, role keyword expansion, related terms, and preferred domain mapping.
- `app/services/search_constraints.py` — `Constraints` parser for version/upgrade directions, identifiers, and comparative constraints.
- `app/services/search_discovery.py` — Discovery query rewriting and discovery score adjustments.
- `app/services/search_cache.py` — Bounded in-memory TTL cache for `/find` results.
- `app/services/fetch_service.py` — `FetchService` and `FetchedPage` with redirect validation, retries, and size/time limits.
- `app/services/visibility.py` — `remove_hidden()` static CSS visibility filter using `tinycss2`.
- `app/services/document_metadata.py` — Publication/modification date and metadata extraction from HTML/headers.
- `app/services/extraction_service.py` — `ExtractionService` and `ExtractedDocument` supporting HTML, XHTML, Markdown, XML, plain text, and PDF.
- `app/services/table_evidence.py` — `comparison_tables()` for selecting relevant rows from large Markdown tables.
- `app/services/slicing_service.py` — `SlicingService` converting extracted sections, tables, and charts into deterministic `SliceRecord`s with stable `slice_id`s.
- `app/services/ranking_service.py` — `RankingService` (`BM25Plus` + structural/evidence features) and `needs_semantic_ranking()`.
- `app/services/hybrid.py` — `rerank()` lazy `FastEmbed` (`BAAI/bge-small-en-v1.5`) + SQLite `slice_embeddings` + RRF fusion.
- `app/services/inspection_service.py` — `InspectionService` orchestrating `/inspect` (`EXTRACTOR_VERSION = "flame-inspect-v2.3"`).
- `app/services/retrieval_service.py` — `RetrievalService` orchestrating `/open`.
- `app/services/cache_service.py` — `CacheService` TTL freshness checks for cached pages.

#### `app/utils/`
- `app/utils/url_utils.py` — `canonicalize_url()` normalizing scheme, host, default ports, fragments, trailing slashes, and query parameter ordering.
- `app/utils/security.py` — `validate_safe_fetch_url()` blocking localhost, private/loopback/link-local/reserved IPs, and unwrapping NAT64 (`64:ff9b::/96`) IPv6 addresses.
- `app/utils/hashing.py` — `sha256_hex()` and deterministic `make_slice_id()`.
- `app/utils/token_estimator.py` — `estimate_tokens()` fast token approximation.
- `app/utils/dates.py` — Shared date parsing and ISO `YYYY-MM-DD` normalization.

---

## 6. Configuration Reference (`app/config.py`)

`Settings` loads configuration from environment variables and `.env` (via `pydantic-settings` with `extra="ignore"`):

| Setting | Env Var | Default | Constraints / Purpose |
| :--- | :--- | :--- | :--- |
| `app_host` | `APP_HOST` | `"127.0.0.1"` | Bind host for Uvicorn |
| `app_port` | `APP_PORT` | `8787` | Bind port for Uvicorn |
| `debug` | `DEBUG` | `false` | FastAPI debug flag |
| `tavily_api_key` | `TAVILY_API_KEY` | `""` | API key for `TavilySearchProvider` |
| `database_url` | `DATABASE_URL` | `"sqlite:///./data/agent_retrieval.db"` | SQLite database URI |
| `http_timeout_seconds` | `HTTP_TIMEOUT_SECONDS` | `15.0` | `> 0`; outbound fetch & `/find` timeout |
| `http_max_response_bytes` | `HTTP_MAX_RESPONSE_BYTES` | `15_000_000` | `> 0`; max download size per page |
| `http_max_redirects` | `HTTP_MAX_REDIRECTS` | `5` | `>= 0`; max HTTP redirects followed |
| `cache_ttl_seconds` | `CACHE_TTL_SECONDS` | `3600` | `>= 0`; TTL for reusable page cache |
| `cache_enabled` | `CACHE_ENABLED` | `true` | Enables caching |
| `find_adaptive_search` | `FIND_ADAPTIVE_SEARCH` | `false` | Enables secondary adaptive `/find` query |
| `wikipedia_fallback_enabled` | `WIKIPEDIA_FALLBACK_ENABLED` | `true` | Enables `WikipediaSearchProvider` fallback |
| `wikipedia_min_interval_seconds` | `WIKIPEDIA_MIN_INTERVAL_SECONDS` | `4.5` | `>= 0`; minimum spacing between Wikipedia requests |
| `find_cache_capacity` | `FIND_CACHE_CAPACITY` | `256` | `1..4096`; in-memory `/find` cache capacity |
| `ranking_mode` | `RANKING_MODE` | `"bm25"` | `"bm25" \| "hybrid" \| "adaptive"` |
| `max_find_results` | `MAX_FIND_RESULTS` | `10` | `1..10`; max results returned by `/find` |
| `max_inspect_slices` | `MAX_INSPECT_SLICES` | `200` | `1..200`; max outline entries returned by `/inspect` |
| `user_agent` | `USER_AGENT` | `"FLAME/1.0 (...)"` | Outbound HTTP `User-Agent` |
| `weight_relevance` | `WEIGHT_RELEVANCE` | `0.50` | `0.0..1.0`; `/find` relevance weight |
| `weight_trust` | `WEIGHT_TRUST` | `0.20` | `0.0..1.0`; `/find` trust weight |
| `weight_freshness` | `WEIGHT_FRESHNESS` | `0.20` | `0.0..1.0`; `/find` freshness weight |
| `weight_role` | `WEIGHT_ROLE` | `0.10` | `0.0..1.0`; `/find` role-match weight |

---

## 7. API Contract & Data Schemas

All endpoints enforce `contract: "agent-search/1"` (`CONTRACT_NAME` in `app/schemas/common.py`).

### Common Types (`app/schemas/common.py`)
- `ContractName`: `Literal["agent-search/1"]`
- `SliceKind`: `Literal["section", "table", "chart"]`
- `WarningCode`: `Literal["login_required", "not_found", "outdated", "injection", "partial", "other"]`
- `ErrorCode`: `Literal["unsupported", "blocked", "not_found", "internal"]`
- `AccountInfo`: optional `username`, `password`, `login_url`, `cookie` (never logged or persisted)
- `WarningOut`: `{ "code": WarningCode, "detail": str }`
- Byte budgets:
  - `MAX_FIND_RESPONSE_BYTES = 65_536` (64 KiB)
  - `MAX_INSPECT_RESPONSE_BYTES = 65_536` (64 KiB)
  - `MAX_OPEN_RESPONSE_BYTES = 262_144` (256 KiB)

### 7.1 `POST /find`

**Request (`FindRequest`):**
```json
{
  "contract": "agent-search/1",
  "query": "Cloudflare Workers pricing",
  "role": "engineering",
  "freshness": { "max_age_days": 365 },
  "source": { "search_url": "https://example.test/search?q=..." },
  "account": null
}
```

**Response (`FindResponse`):**
```json
{
  "results": [
    {
      "url": "https://developers.cloudflare.com/workers/platform/pricing/",
      "title": "Pricing · Cloudflare Workers docs",
      "date": "2026-01-15",
      "trust": 0.85,
      "why": "Matches cloudflare, pricing, workers; product pricing URL; publisher domain"
    }
  ]
}
```
- `results` has at most `MAX_FIND_RESULTS` (`10`) items.
- `date` is strictly validated as `YYYY-MM-DD` or `null` (never fabricated from fetch timestamps).
- `trust` is bounded in `[0.0, 1.0]`.
- `why` is capped at `300` characters.

### 7.2 `POST /inspect`

**Request (`InspectRequest`):**
```json
{
  "contract": "agent-search/1",
  "url": "https://developers.cloudflare.com/workers/platform/pricing/",
  "query": "Cloudflare Workers pricing",
  "account": null
}
```

**Response (`InspectResponse`):**
```json
{
  "outline": [
    {
      "slice_id": "s_a1b2c3d4e5f60708",
      "kind": "table",
      "title": "Workers Pricing — Free vs Paid",
      "tokens": 142
    }
  ],
  "warnings": [
    {
      "code": "partial",
      "detail": "Outline limited to the highest ranked slices."
    }
  ]
}
```
- `outline` has at most `MAX_INSPECT_SLICES` (`200`) items and is iteratively trimmed in `_plan()` until the serialized JSON fits within `MAX_INSPECT_RESPONSE_BYTES` (`65_536` bytes), reserving room for `warnings`.
- `_outline_title()` enriches generic table titles like `"Table 1"` by appending the best matching row label from the table (e.g., `"Table 1 — Free"`).

### 7.3 `POST /open`

**Request (`OpenRequest`):**
```json
{
  "contract": "agent-search/1",
  "url": "https://developers.cloudflare.com/workers/platform/pricing/",
  "slice_id": "s_a1b2c3d4e5f60708",
  "account": null
}
```

**Response (`OpenResponse`):**
```json
{
  "slice_id": "s_a1b2c3d4e5f60708",
  "kind": "table",
  "content": "| Plan | Requests | Price |\n| --- | --- | --- |\n| Free | 100,000/day | $0 |",
  "date": "2026-01-15",
  "warnings": []
}
```
- Enforces `MAX_OPEN_RESPONSE_BYTES` (`262_144` bytes) via binary search truncation in `_fit_response_budget()` if an individual slice is unexpectedly huge, appending a `"partial"` warning when truncated.
- Appends an `"outdated"` warning if a newer `PageRecord` has already been indexed for the same `canonical_url`.

---

## 8. Database Schema & Persistence (`app/database/db.py`)

SQLite is configured with `PRAGMA foreign_keys = ON;` and managed via `get_db()` (automatic commit on exit, rollback on exception).

### Tables

1. **`pages`**
   - `id INTEGER PRIMARY KEY AUTOINCREMENT`
   - `canonical_url TEXT NOT NULL`
   - `original_url TEXT NOT NULL`
   - `title TEXT NOT NULL DEFAULT ''`
   - `published_date TEXT`
   - `modified_date TEXT`
   - `fetched_at TEXT NOT NULL`
   - `content_hash TEXT NOT NULL`
   - `http_status INTEGER`
   - `content_type TEXT`
   - `extractor_version TEXT NOT NULL`
   - `status TEXT NOT NULL DEFAULT 'success'`
   - `UNIQUE(canonical_url, content_hash)`

2. **`page_aliases`**
   - `page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE`
   - `url TEXT NOT NULL`
   - `PRIMARY KEY (page_id, url)`
   - Allows `/open` to resolve a requested URL even when the origin redirected to a different `final_url` or declared a different canonical URL.

3. **`slices`**
   - `id INTEGER PRIMARY KEY AUTOINCREMENT`
   - `page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE`
   - `slice_id TEXT NOT NULL UNIQUE`
   - `kind TEXT NOT NULL` (`'section'`, `'table'`, or `'chart'`)
   - `title TEXT NOT NULL DEFAULT ''`
   - `content TEXT NOT NULL`
   - `token_estimate INTEGER NOT NULL DEFAULT 0`
   - `structural_path TEXT`
   - `ordinal INTEGER NOT NULL DEFAULT 0`
   - `content_hash TEXT NOT NULL`
   - `created_at TEXT NOT NULL`

4. **`slice_embeddings`**
   - `digest TEXT PRIMARY KEY` — SHA-256 of `f"{MODEL}\0{title}\n{content}"`
   - `vector BLOB NOT NULL` — Raw little-endian `float32` (`<f4`) 384-dimensional unit vector bytes (`1536` bytes/slice)

5. **`warnings`**
   - `id INTEGER PRIMARY KEY AUTOINCREMENT`
   - `page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE`
   - `slice_id TEXT`
   - `code TEXT NOT NULL`
   - `detail TEXT NOT NULL`

### Indexes
- `idx_pages_canonical_url` on `pages(canonical_url)`
- `idx_slices_page_id` on `slices(page_id)`
- `idx_slices_slice_id` on `slices(slice_id)`

---

## 9. `/find` Discovery, Ranking & Wikipedia Fallback

`SearchService.find_sources()` (`app/services/search_service.py`) executes the following pipeline:

1. **Validation & Timeout:**
   - Rejects blank queries with `422` (`AppError("unsupported", "Query cannot be blank.", 422)`).
   - Bounds provider execution under `asyncio.timeout(cfg.http_timeout_seconds)`.
2. **Provider Routing:**
   - If `source.search_url` is supplied -> `SuppliedSearchURLProvider`.
   - Otherwise -> `TavilySearchProvider` (using `TAVILY_API_KEY`, `freshness.max_age_days`, and shared `ProviderCooldown`).
   - `WikipediaSearchProvider` (`app/providers/search/wikipedia.py`) handles reference queries (`is_reference_query`) and quota-exhausted fallback while respecting `wikipedia_min_interval_seconds` (`4.5s` default) and reusing connections/candidates across related reference queries (`69fe945`).
3. **Candidate Scoring & Deduplication:**
   - Extracts query terms (`query_terms`), related concepts (`related_terms`), role keywords (`role_keywords`), and structural constraints (`Constraints.parse(query)`).
   - Evaluates each result via `candidate()` (`search_scoring.py`) + `assess_source()` (`search_trust.py`) + `discovery_score()` (`search_discovery.py`) + `constraints.adjust()`.
   - Handles comparative queries (`vs` / `versus` / `compare`) by rewarding coverage of each compared side and tracking uncovered terms during greedy selection.
   - Handles C++ reference queries (`cpp.py`) by grouping legacy aliases by operation (`("cpp", topic)`).
   - Applies a secondary `bm25_scores()` lexical tie-breaker (`cfg.weight_relevance * 0.15 * lexical[key]`) separately for primary and secondary adaptive batches.
4. **Diversity & Budget Packing:**
   - Greedily selects top results with a mild per-host repetition penalty (`-0.015 * min(3, counts[host])`) and comparative novelty bonus (`0.12 * covered_ratio`) while ensuring the serialized `FindResponse` fits within `MAX_FIND_RESPONSE_BYTES` (`65_536` bytes) and `cfg.max_find_results` (`10`).

---

## 10. `/inspect` Extraction, CSS Visibility & Table Evidence

`InspectionService.inspect_page()` (`app/services/inspection_service.py`) runs in two phases:

### Phase A — Async Bounded Fetch (`FetchService`)
- Enforces `get_settings().http_timeout_seconds` around `self.fetcher.fetch(url)` (returning `504` `AppError("blocked", ...)` on `TimeoutError`).
- `validate_safe_fetch_url()` checks every URL and redirect target against private/loopback/link-local/reserved IP ranges, including unwrapping NAT64 `64:ff9b::/96` IPv6 addresses.
- Enforces `http_max_redirects` and `http_max_response_bytes`.

### Phase B — Worker-Thread Processing (`_process`)
Executed via `await asyncio.to_thread(self._process, source, url, query)`:

1. **Canonicalization & Extraction (`ExtractionService`):**
   - Canonicalizes `source.final_url` via `canonicalize_url()`.
   - Extracts `ExtractedDocument` (title, dates, sections, tables, charts, warnings) from HTML, XHTML, PDF, Markdown, XML, or plain text.
   - **Static CSS Visibility Filtering (`app/services/visibility.py`):**
     - `remove_hidden(soup, hidden_text)` parses `<style>` blocks (with `media` in `{"", "all", "screen"}`) and inline `style` attributes using `tinycss2`.
     - Resolves CSS specificity (`#id` = 3, `.class` = 2, `tag` = 1, inline = 4) and `!important` priority in source order.
     - Removes any element whose resolved `display` is `none` or `visibility` is `hidden` / `collapse`, recording its text into `hidden_text` for prompt-injection inspection/warnings.
2. **Comparison Table Views (`app/services/table_evidence.py`):**
   - `comparison_tables(doc.raw_tables, query)` inspects oversized Markdown tables (`estimate_tokens(text) > MAX_SLICE_TOKENS`).
   - When the query mentions at least 2 distinct non-numeric row labels from the table, it emits a bounded, source-ordered `(selected rows)` table slice containing only the header, Markdown separator, and matching rows—allowing multi-entity comparisons to fit inside a single slice!
3. **Deterministic Slicing (`SlicingService`):**
   - Builds `SliceRecord`s from `raw_sections`, `raw_tables`, and `raw_charts` with deterministic SHA-256-derived `slice_id`s anchored to `EXTRACTOR_VERSION = "flame-inspect-v2.3"` and the raw response digest.
4. **Adaptive Hybrid Ranking (`RankingService` + `hybrid.rerank`):**
   - Described in detail in Section 11 below.
5. **Persistence & Response Planning:**
   - Saves `PageRecord`, `page_aliases` (`requested` + `url`), `SliceRecord`s (up to `max_inspect_slices`), and `WarningRecord`s in SQLite.
   - Calls `_plan()` to pack `SliceOutline`s into `InspectResponse` within `MAX_INSPECT_SLICES` and `MAX_INSPECT_RESPONSE_BYTES`.

---

## 11. The Adaptive Hybrid Ranking Engine

This branch's signature feature is its three-stage **Adaptive Hybrid** slice ranker, controlled by `RANKING_MODE` (`"bm25"`, `"hybrid"`, or `"adaptive"`).

### Stage 1: Inspect V2 Lexical & Structural Scoring (`RankingService.rank_slices`)

Located in `app/services/ranking_service.py`:

- **Tokenization:** Normalizes fiscal-year prefixes (`FY2024` / `FY-2024` -> `2024`) and extracts word tokens, separating stop words (`_STOP`) and 4-digit years (`(19|20)\d\d`) from core `subject` terms.
- **BM25Plus + Coverage + Proximity:**
  - Computes `BM25Plus(corpus, delta=0)` over `tokens(title) + tokens(content)`.
  - Computes `coverage = len(subject & present) / len(subject)`.
  - Computes `nearby`: maximum number of distinct `subject` terms appearing within a 24-token sliding window in the slice body (rewarding dense evidence rather than keyword repetition).
  - Base score:
    `0.38 * (raw / peak) + 0.32 * coverage + 0.20 * (nearby / len(subject))`
- **Exact Phrase & Year Signals:**
  - `+0.18` if the normalized query phrase appears verbatim in `content`.
  - `+0.25 * len(years & present) / len(years)` when query years match.
- **Factual Prose & Boilerplate Signals (`section` slices):**
  - `factual_prose()` adds up to `+0.18` for sentences that overlap `subject` and contain non-year numeric values (with `0.4x` scaling if query years are missing from that sentence).
  - Penalizes boilerplate navigation/intro text (`"this report discusses"`, `"this guide covers"`, `"see the table of contents"`) by `-0.20`.
- **Biographical Date Support (`requested_date_support`):**
  - For queries asking for birth dates (`birth date`, `date of birth`, `when was ... born`), verifies the subject appears in the slice title and looks in the first 700 characters for explicit `born`/`birth`/`b.` markers or `(date – ...)` biographical ranges, adding `+3.0 * 0.9 = +2.7`.
- **Table Evidence Support (`table` slices):**
  - `_table_support()` checks pipe-delimited rows that contain digits in value columns (`cells[1:]`) and match `subject` terms in the row label (`cells[0]`), scoring `0.62 * best_row_precision + 0.40 * subject_coverage`.
  - `readable_table()` adds `+0.12` for properly formatted Markdown tables (header + `| --- |` separator), while malformed pipe tables receive `-0.35`.
  - Matching both a numeric row label AND query fiscal years in the table header adds `+0.3 * support * year_overlap`.

### Stage 2: Adaptive Semantic Gate (`needs_semantic_ranking`)

Located in `app/services/ranking_service.py`:

```python
def needs_semantic_ranking(mode: str, query: str, ranked: Sequence[SliceRecord]) -> bool:
    if len(ranked) < 2 or mode == "bm25":
        return False
    if mode == "hybrid":
        return True
    # mode == "adaptive"
    ...
```

When `RANKING_MODE=adaptive`, semantic inference is **skipped** if:
- There are fewer than 2 slices, OR
- The query's full token set matches `ranked[0].title` uniquely, OR
- `ranked[0]` covers every meaningful term (`wanted`, including years) AND no other slice (`ranked[1:]`) covers all of `wanted`.

Semantic inference is **triggered** only when the top lexical hit is ambiguous (either `ranked[0]` is missing some query terms/years, or multiple slices tie on full term coverage).

### Stage 3: FastEmbed + SQLite Vector Cache + RRF (`app/services/hybrid.py`)

When `needs_semantic_ranking()` returns `True`:
1. **Lazy Singleton Model (`_load()`):** Loads `fastembed.TextEmbedding(model_name="BAAI/bge-small-en-v1.5", threads=4)` once under `@lru_cache(maxsize=1)` and a thread `Lock`.
2. **Top-16 Candidate Window:** Reranks `ranked[:16]` while preserving `ranked[16:]`.
3. **SHA-256 Vector Cache (`slice_embeddings`):**
   - Computes `digest = sha256(f"{MODEL}\0{item.title}\n{item.content}")`.
   - Fetches cached 384-dim `float32` vectors (`384 * 4 = 1536` bytes) from SQLite `slice_embeddings` in batches of 500.
   - Embeds only `[query, *missing_texts]` (never persisting the query vector).
   - In `adaptive` mode (`adaptive=True`), calls `model.embed(inputs, batch_size=2)` to prevent FastEmbed from padding short passages to the longest passage in a large batch on CPU (`c31ebcb`).
   - Validates output shape `(1 + len(missing), 384)` and `np.isfinite`, then persists newly computed slice vectors to `slice_embeddings`.
4. **Reciprocal Rank Fusion (RRF) + Top Anchor Guard:**
   - Computes cosine similarity via `vectors @ query_vec`.
   - Computes RRF score for candidate `i`:
     `1.35 / (61 + i) + 0.85 / (60 + positions[i])`
     (giving lexical Stage 1 index `i` weight `1.35` and semantic rank `positions[i]` weight `0.85`).
   - If the original Stage 1 top slice (`ranked[0]`) is a `"table"` or its title contains the full query string, it is pinned back to position `0` so semantic reranking never demotes an exact table or title match.

---

## 12. Privacy-Safe Benchmark Tracing (`app/benchmark_trace.py`)

When enabled, `BenchmarkTrace` wraps the ASGI app to log request/response metadata for `/find`, `/inspect`, and `/open` to `data/benchmark-<timestamp_ns>.jsonl` (file permissions `0o600`):

- **Zero Raw Content Logged:** Queries, URLs, and `slice_id`s are replaced with keyed 10-byte `blake2s` hashes using a per-process ephemeral 32-byte key (`os.urandom(32)`).
- **Recorded Fields:**
  - `endpoint`, `started_ns`, `status`, `bytes`, `ms`
  - Hashed `query`, `url`, `slice_id`, `results` URLs, `outline` slice IDs
  - `error` code, `warnings` codes, `content_chars`, `kind`
  - `incomplete: true` if request/response exceeded size bounds or failed JSON parsing.

---

## 13. Interactive Web UI (`GET /ui`)

`app/ui/index.html` (served by `app/api/routes/ui.py`) provides a single-page testing workbench:
- **Panel 1 (`/find`):** Enter `query`, `role`, optional `max_age_days`, and optional `source.search_url`; view ranked URLs with `date`, `trust`, `why`, latency, and payload size.
- **Panel 2 (`/inspect`):** Click `Inspect ->` on any `/find` result (or paste any URL) to inspect slices, token estimates, slice kinds, and `warnings`.
- **Panel 3 (`/open`):** Click `Open ->` on any slice in the outline to fetch and display its exact stored content from SQLite, plus raw JSON toggles for all three endpoints.

---

## 14. Benchmarking Scripts & Test Suite

### Scripts (`scripts/`)
- `scripts/run-benchmark.sh` — Runs `check`, `practice`, or `final` benchmark modes against `https://bench.hack.produck.dev`.
- `scripts/benchmark_inspect.py` — Benchmarks all three `RANKING_MODE`s (`bm25`, `hybrid`, `adaptive`) on Inspect V2.
- `scripts/benchmark_find.py`, `scripts/benchmark_find_adaptive.py`, `scripts/benchmark_find_challenge.py`, `scripts/benchmark_find_holdout.py`, `scripts/benchmark_find_load.py`, `scripts/benchmark_find_unseen.py`, `scripts/report_find_unseen.py` — Offline, load, paraphrase, adaptive, and unseen `/find` evaluation harnesses.
- `scripts/audit_readable_evidence.py` — Audits readable evidence extraction against `tests/fixtures/readable_evidence.json`.

### Test Suite (`tests/`)
Organized into four layers:
- **Contract Tests (`tests/contract/`):**
  - `test_find_contract.py`, `test_find_pipeline.py`, `test_inspect_contract.py`, `test_open_contract.py`
- **Unit Tests (`tests/unit/`):**
  - `test_adaptive.py`, `test_hybrid.py`, `test_extraction_quality.py`, `test_grader_readable.py`, `test_remaining_evidence.py`, `test_inspect_edge_cases.py`, `test_open_repositories.py`, `test_find_trust_order.py`, `test_search_cache.py`, `test_search_discovery.py`, `test_search_quota_fallback.py`, `test_search_scoring.py`, `test_trust_signals.py`, `test_security.py`, `test_url_utils.py`, `test_wikipedia_relevance.py`
- **Integration Tests (`tests/integration/`):**
  - `test_inspect_v2.py`, `test_open_endpoint.py`, `test_evidence_versions.py`, `test_grader_readable_open.py`, `test_benchmark_trace.py`, `test_ui_route.py`
- **Benchmark Tests (`tests/benchmark/`):**
  - `test_find_adaptive.py`, `test_find_benchmark.py`, `test_find_constraints.py`, `test_find_hard.py`, `test_find_load.py`, `test_find_paraphrases.py`, `test_find_reliability.py`, `test_find_trust.py`

---

## 15. Local Setup, Running & Verification

### 1. Install Dependencies
```bash
.venv/bin/pip install -r requirements.txt
# Optional: install fastembed if running RANKING_MODE=hybrid or RANKING_MODE=adaptive
.venv/bin/pip install fastembed
```

### 2. Configure `.env`
```env
APP_HOST=127.0.0.1
APP_PORT=8787
DEBUG=false
TAVILY_API_KEY=your_tavily_key_here
DATABASE_URL=sqlite:///./data/agent_retrieval.db
RANKING_MODE=adaptive
HTTP_TIMEOUT_SECONDS=15.0
CACHE_ENABLED=true
WIKIPEDIA_FALLBACK_ENABLED=true
```

### 3. Run the Test Suite
```bash
.venv/bin/python -m pytest -q
```

### 4. Start the Server & Open the UI
```bash
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8787 --reload
```
Then open `http://127.0.0.1:8787/ui` in your browser (or `http://127.0.0.1:8787/docs` for OpenAPI).

### 5. Run Benchmark Smoke Check
```bash
MODE=check QUERY="Cloudflare Workers pricing" ENGINE_CMD=".venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8787" bash scripts/run-benchmark.sh
```

---

## 16. Summary of Key Strengths

- **Token Efficiency:** Agents inspect a compact outline (`SliceOutline`) and open only the exact winning slice (`section`, `table`, or `chart`), avoiding full-page 40,000-token context dumps.
- **Evidence Grounding:** `RankingService` prioritizes rows with numeric values, readable Markdown tables, exact fiscal years, and 24-token term proximity, while `comparison_tables()` isolates relevant rows from huge multi-entity tables.
- **Security & Robustness:** SSRF protection across redirects (including NAT64 IPv6 unwrapping), static `tinycss2` CSS hidden-text removal, non-blocking `asyncio.to_thread` processing, and graceful fallback when `fastembed` is absent.
- **Speed + Accuracy Balance (`adaptive` mode):** Lexical hits finish in milliseconds without touching ONNX/FastEmbed, while genuinely ambiguous queries leverage cached `BAAI/bge-small-en-v1.5` embeddings fused via RRF.

---

## 17. Detailed File-by-File Walkthrough

To make onboarding and code review effortless for every teammate, this section documents the exact responsibilities, key classes, and key functions of each module in the repository.

### 17.1 Core Application & Configuration

#### `app/main.py`
- **`lifespan(_app: FastAPI)`:** Async context manager invoked on server startup; calls `init_db()` so all SQLite tables (`pages`, `page_aliases`, `slices`, `slice_embeddings`, `warnings`) and indexes exist before the first request arrives.
- **`create_app() -> FastAPI`:** Constructs the FastAPI application (`title="Agent-Oriented Web Retrieval Middleware"`, `version="1.0.0"`, `redirect_slashes=False`), registers exception handlers via `register_error_handlers()`, and includes routers for `find`, `inspect`, `open`, and `ui`.
- **`app`:** Module-level ASGI app instance imported by Uvicorn (`uvicorn app.main:app`).

#### `app/config.py`
- **`Settings(BaseSettings)`:** Reads `.env` and environment variables with strict Pydantic validation (`gt=0`, `ge=0`, `le=200`, `Literal["bm25", "hybrid", "adaptive"]`).
- **`get_settings() -> Settings`:** Cached with `@lru_cache(maxsize=1)` so settings are parsed once per process.

#### `app/exceptions.py`
- **`AppError(Exception)`:** Structured application error carrying `code: ErrorCode`, `message: str`, and `status_code: int`. Caught globally in `app/api/error_handlers.py` and serialized into `{ "error": { "code": ..., "message": ... } }`.

#### `app/api/dependencies.py`
- Provides FastAPI `Depends(...)` factories for `SearchService`, `InspectionService`, and `RetrievalService`.

#### `app/api/error_handlers.py`
- Registers handlers for `AppError`, `RequestValidationError`, and generic `Exception` so every error response follows the `agent-search/1` error contract without leaking stack traces.

---

### 17.2 Search & `/find` Pipeline

#### `app/api/routes/find.py`
- Exposes `POST /find` accepting `FindRequest` and returning `FindResponse`.
- Calls `SearchService.find_sources(query, role, freshness, source)`.

#### `app/services/search_service.py`
- **`SearchService`:**
  - Holds a shared `ProviderCooldown` instance to respect `429 Retry-After` headers across concurrent `/find` requests.
  - Selects `SuppliedSearchURLProvider` when `source.search_url` is provided, or `TavilySearchProvider` otherwise.
  - Coordinates `WikipediaSearchProvider` fallback and reference lookup handling.
  - Normalizes and scores every `RawSearchResult` using `candidate()`, `discovery_score()`, `Constraints.adjust()`, and C++ reference grouping (`cpp.py`).
  - Separately computes `bm25_scores()` for primary and adaptive-secondary result groups so noisy secondary batches cannot distort primary lexical rankings.
  - Packs up to `cfg.max_find_results` (`10`) results within `MAX_FIND_RESPONSE_BYTES` (`65_536` bytes) using a host-diversity & comparative-novelty priority function.

#### `app/providers/search/tavily.py`
- **`TavilySearchProvider`:**
  - Sends async `POST https://api.tavily.com/search` requests using `httpx.AsyncClient(trust_env=False)`.
  - Applies `expand_query(query, role)` and `preferred_domains(query, role)` when appropriate.
  - Sets `start_date` when `max_age_days` is provided and uses `topic="news"` for release/changelog queries with freshness bounds.
  - Supports C++ `vector_topics` parallel queries across official C++ reference domains (`DOMAINS`).
  - Optionally executes a bounded secondary `followup_query()` when `find_adaptive_search=True` and the top 3 results lack a `strong_candidate()`.

#### `app/providers/search/wikipedia.py`
- **`WikipediaSearchProvider`:**
  - `is_reference_query(query)` detects factual attribute questions (`birth date`, `date of birth`, `death date`, `population`, `revenue`, `net income`, `annual revenue`, `release history`, `release date`, `founding date`, `capital city`).
  - `reference_query(query)` extracts the core entity subject from natural-language questions (e.g. `"who wrote ..."`, `"when did ... open"`, `"capital city of ..."`).
  - `title_key(title)` normalizes punctuation while preserving language tokens such as `C`, `C++`, and `C#`.
  - `title_bonus(subject, title)` grants `+0.75` for exact title matches and `+0.45` for qualified titles such as `"<subject> (novel)"`.

#### `app/providers/search/adaptive.py`
- **`strong_candidate(row, terms)`:** Checks whether a top-3 search result already represents an authoritative brand, `.gov`/`.edu`/`.int` institution, or high-scoring reference page covering the query terms without sponsored/affiliate flags.
- **`repeated_hosts(rows)`:** Extracts up to 3 hosts from the top 5 results to exclude on the adaptive follow-up query.
- **`followup_query(query, first, rows)`:** Constructs a differently worded suffix query (`dataset download`, `pricing fees`, `reference manual`, or `support documentation`) strictly from the original user query (never from untrusted result snippets).

#### `app/providers/search/supplied_url.py`
- **`SuppliedSearchURLProvider`:** Safely fetches and parses a benchmark-supplied `source.search_url` (HTML or JSON search results) with SSRF validation.

#### `app/providers/search/cooldown.py`
- **`ProviderCooldown` & `retry_seconds()`:** Tracks upstream `429` cooldown windows and rejects requests cleanly during active backoff without hammering upstream APIs.

#### `app/providers/search/common.py`
- **`read_body()` & `parse_results()`:** Bounded streaming response reader and normalizer turning JSON payloads into `RawSearchResult` instances.

#### `app/services/search_scoring.py`
- **`bm25_scores()` & `candidate()`:** Computes query-result relevance, freshness decay from ISO dates, demotions for version-pinned legacy subdomains (e.g., `v3.`), and demotions for comparison/aggregator spam or paywalled/WAF-heavy hosts.

#### `app/services/search_trust.py`
- **`assess_source()`:** Evaluates domain authority, publisher/official-docs signals, date presence, and promotional/keyword-stuffed indicators to produce a calibrated `trust` score in `[0.0, 1.0]`.

#### `app/services/search_intent.py`
- Provides `words()`, `tokens()`, `query_terms()`, `related_terms()`, `role_keywords()`, `expand_query()`, and `preferred_domains()` to differentiate `sales`, `security`, `finance`, and `engineering` queries.

#### `app/services/search_constraints.py`
- **`Constraints.parse(query)` & `Constraints.adjust()`:** Detects version upgrade directions (e.g., `v3` -> `v4`), code identifiers, and strict query constraints, adjusting candidate scores accordingly.

#### `app/services/search_discovery.py`
- **`discovery_query()` & `discovery_score()`:** Refines open-ended discovery queries and adjusts scores using provider batch rank and title/URL match signals.

#### `app/services/search_cache.py`
- Bounded in-memory TTL cache (`find_cache_capacity` default `256`) for `/find` responses.

---

### 17.3 Fetch, Extraction, Visibility & Slicing (`/inspect`)

#### `app/api/routes/inspect.py`
- Exposes `POST /inspect` accepting `InspectRequest` and returning `InspectResponse`.

#### `app/services/fetch_service.py`
- **`FetchService.fetch(url, account=None)`:**
  - Enforces SSRF safety via `validate_safe_fetch_url()` on the initial URL and every redirect hop (`http_max_redirects`).
  - Supports optional `AccountInfo` cookie or same-host HTML form login for gated test sites without leaking session cookies across origins on redirects.
  - Retries once on transient `429`/`502`/`503`/`504`/timeout/DNS failures within the overall deadline.
  - Validates `content-type` against supported MIME types (`text/html`, `application/xhtml+xml`, `application/pdf`, `text/plain`, `text/markdown`, `text/x-markdown`, `application/xml`, `text/xml`).

#### `app/services/visibility.py`
- **`remove_hidden(soup, hidden_text)`:**
  - Parses `<style>` elements (filtering by `media` in `{"", "all", "screen"}`) and inline `style` attributes with `tinycss2`.
  - Tracks rule specificity (`#id` = 3, `.class` = 2, `tag` = 1, inline = 4), `!important` flag, and source `(line, column)` order.
  - Decomposes nodes resolving to `display: none` or `visibility: hidden|collapse` and appends their text to `hidden_text` so hidden prompt injections never enter visible slices.

#### `app/services/extraction_service.py`
- **`ExtractionService.extract(body, canonical_url, content_type)`:**
  - Extracts structured `ExtractedDocument` (`title`, `published_date`, `modified_date`, `raw_sections`, `raw_tables`, `raw_charts`, `warnings`) across HTML, XML, Markdown, plain text, and PDF (`pypdf`).
  - Normalizes HTML tables (`colspan`/`rowspan`) into clean Markdown pipe tables.
  - Falls back to `trafilatura` when primary structural DOM extraction yields insufficient text.
  - Detects and warns on login-gated shells (`login_required`) and hidden/injection text (`injection`).

#### `app/services/table_evidence.py`
- **`comparison_tables(tables, query)`:**
  - Scans tables exceeding `MAX_SLICE_TOKENS`.
  - Matches non-numeric row labels (`len >= 3`) against normalized query tokens.
  - If at least 2 distinct queried row labels match and the resulting subset fits within `MAX_SLICE_TOKENS`, appends a bounded `(selected rows)` table slice with its own deterministic `path` (`selection:<index>:<sha256>`).

#### `app/services/slicing_service.py`
- **`SlicingService.build_slices(page_id, page_content_hash, document)`:**
  - Splits oversized sections at paragraph/word boundaries and oversized tables by rows (repeating Markdown table headers and separator lines on every part).
  - Generates stable `slice_id`s via `make_slice_id(canonical_url, page_content_hash, kind, part_path, part_ordinal)`.
  - Computes `token_estimate` via `estimate_tokens()` and `content_hash` via `sha256_hex()`.

#### `app/services/document_metadata.py`
- Extracts normalized `published_date` and `modified_date` from HTML `<meta>` tags, JSON-LD, `<time>` elements, and document headers.

---

### 17.4 Ranking, Hybrid Reranking & Retrieval (`/inspect` & `/open`)

#### `app/services/ranking_service.py`
- **`RankingService.rank_slices(query, slices)`:** Stage 1 lexical + structural + evidence ranker (`BM25Plus` + 24-token proximity + factual prose + birth-date support + table row/header support).
- **`outline_title(record, terms)`:** Enriches generic `"Table N"` titles with the best matching row label for `/inspect` readability.
- **`needs_semantic_ranking(mode, query, ranked)`:** Adaptive gate deciding whether to invoke `hybrid.rerank`.

#### `app/services/hybrid.py`
- **`rerank(query, ranked, db_path, *, adaptive=False)`:**
  - Lazily initializes `BAAI/bge-small-en-v1.5` via `fastembed.TextEmbedding`.
  - Fetches/stores 384-dim `float32` unit vectors in SQLite `slice_embeddings`.
  - Uses `batch_size=2` when `adaptive=True` to minimize CPU padding overhead.
  - Fuses Stage 1 lexical rank and semantic cosine rank via RRF (`1.35 / (61 + i) + 0.85 / (60 + positions[i])`), pinning exact title/table rank-0 hits.

#### `app/services/inspection_service.py`
- **`InspectionService` (`EXTRACTOR_VERSION = "flame-inspect-v2.3"`):**
  - Orchestrates `FetchService.fetch()`, `asyncio.to_thread(self._process, ...)`, `comparison_tables()`, `SlicingService`, `RankingService`, optional `hybrid.rerank()`, SQLite persistence (`PageRepository`, `SliceRepository`), and `_plan()` response budgeting.

#### `app/api/routes/open.py` & `app/services/retrieval_service.py`
- **`RetrievalService.open_slice(url, slice_id)`:**
  - Canonicalizes `url`, queries `SliceRepository.get_slice_with_page()`, collects page/slice `warnings`, checks if a newer page version exists (`outdated` warning), formats `date` safely (`_safe_iso_date`), and enforces `MAX_OPEN_RESPONSE_BYTES` via `_fit_response_budget()`.

#### `app/repositories/page_repository.py` & `app/repositories/slice_repository.py`
- **`PageRepository`:** Saves and queries `pages`, `page_aliases`, and `warnings` (deduplicating identical warnings on re-save).
- **`SliceRepository`:** Saves `slices` with `ON CONFLICT(slice_id) DO UPDATE`, lists slices by `page_id`, and resolves `(url, slice_id)` across `canonical_url`, `original_url`, and `page_aliases`.

#### `app/services/cache_service.py`
- **`CacheService`:** Checks `CACHE_ENABLED` and `CACHE_TTL_SECONDS` against `fetched_at` timestamps to determine whether a stored `PageRecord` is fresh enough to reuse.

---

### 17.5 Utilities

- **`app/utils/url_utils.py`:** `canonicalize_url()` strips fragments, lowercases scheme/host, removes default `:80`/`:443` ports, normalizes trailing slashes, sorts query parameters, and rejects non-HTTP(S) schemes.
- **`app/utils/security.py`:** `validate_safe_fetch_url()` resolves hostnames and rejects private, loopback, link-local, multicast, unspecified, or reserved IPs (including IPv4-mapped IPv6 and NAT64 `64:ff9b::/96` addresses).
- **`app/utils/hashing.py`:** `sha256_hex()` and `make_slice_id()` (`s_<16-hex>`).
- **`app/utils/token_estimator.py`:** `estimate_tokens()` lightweight token counter.
- **`app/utils/dates.py`:** Date parsing and `YYYY-MM-DD` validation/formatting.

---

## 18. End-to-End Request Lifecycle Walkthrough

To make the interaction between all layers concrete, below is the exact step-by-step execution trace for a multi-step agent lookup (e.g., `"IBM 2023 Q3 revenue"`).

### Step 1: Agent Calls `POST /find`
1. `app/api/routes/find.py` validates `FindRequest` (`contract == "agent-search/1"`, non-empty `query`).
2. `SearchService.find_sources()` checks the in-memory `search_cache` and initializes `TavilySearchProvider` (or `WikipediaSearchProvider` / `SuppliedSearchURLProvider`).
3. `TavilySearchProvider.search()` expands the query for the caller's `role`, checks `ProviderCooldown`, and issues a bounded `httpx` request to `https://api.tavily.com/search`.
4. `search_scoring.candidate()` + `search_trust.assess_source()` + `search_discovery.discovery_score()` + `Constraints.adjust()` score each URL on relevance, domain trust, freshness, and role fit.
5. `SearchService` applies a secondary BM25 tie-breaker, enforces host diversity, packs up to 10 `FindResult`s within `65_536` bytes, and returns `{ "results": [...] }`.

### Step 2: Agent Calls `POST /inspect` on the Top URL
1. `app/api/routes/inspect.py` validates `InspectRequest` (`url`, `query`, optional `account`).
2. `InspectionService.inspect_page()` enforces `http_timeout_seconds` around `FetchService.fetch(url)`.
3. `FetchService` validates the URL (and every redirect hop) via `validate_safe_fetch_url()`, enforces `http_max_response_bytes`, and returns `FetchedPage(final_url, status_code, content_type, body, fetched_at)`.
4. `InspectionService` dispatches `self._process(source, url, query)` to a worker thread via `asyncio.to_thread`.
5. Inside `_process()`:
   - `canonicalize_url(source.final_url)` normalizes the destination URL.
   - `ExtractionService.extract()` parses the HTML/PDF, runs `visibility.remove_hidden()` (`tinycss2`) to strip hidden prompt-injection elements, extracts Markdown tables, and records any `injection` / `login_required` warnings.
   - `comparison_tables()` inspects any oversized Markdown tables (`> MAX_SLICE_TOKENS`) and generates compact `(selected rows)` views if multiple queried row labels match.
   - `SlicingService.build_slices()` converts sections, tables, and charts into deterministic `SliceRecord`s with unique `slice_id`s.
   - `RankingService.rank_slices()` runs Stage 1 (`BM25Plus`, 24-token proximity, factual prose, birth-date support, table row/header support).
   - `needs_semantic_ranking(mode, query, ranked)` checks whether Stage 3 is needed:
     - If `RANKING_MODE=adaptive` and Stage 1 already has an unambiguous winner, FastEmbed is skipped completely.
     - If `RANKING_MODE=hybrid` or the query is ambiguous under `adaptive`, `hybrid.rerank()` computes/loads cached 384-dim `BAAI/bge-small-en-v1.5` vectors from SQLite `slice_embeddings` (using `batch_size=2` in `adaptive` mode) and fuses Stage 1 + semantic ranks via RRF.
   - `PageRepository` and `SliceRepository` persist the `PageRecord`, `page_aliases` (for both `requested` and canonical `url`), top `max_inspect_slices` `SliceRecord`s, and `WarningRecord`s in SQLite.
   - `_plan()` enriches generic table titles (`"Table 1 — Revenue"`) and trims the `outline` if needed to stay under `65_536` bytes.
6. `/inspect` returns `{ "outline": [...], "warnings": [...] }`.

### Step 3: Agent Calls `POST /open` on the Top `slice_id`
1. `app/api/routes/open.py` validates `OpenRequest` (`url`, `slice_id`).
2. `RetrievalService.open_slice()` canonicalizes `url` and queries `SliceRepository.get_slice_with_page()`, matching against `pages.canonical_url`, `pages.original_url`, or `page_aliases.url`.
3. `RetrievalService` loads page/slice warnings, checks if a newer `PageRecord` has superseded this page (`"outdated"` warning), formats `date` (`YYYY-MM-DD` or `null`), and runs `_fit_response_budget()` (`262_144` bytes max).
4. `/open` returns `{ "slice_id": ..., "kind": ..., "content": ..., "date": ..., "warnings": [...] }` in milliseconds without making any outbound HTTP requests.

---

## 19. Troubleshooting & Operational Notes

| Symptom | Likely Cause | Fix |
| :--- | :--- | :--- |
| `ModuleNotFoundError: No module named 'tinycss2'` | `.venv` has not installed updated `requirements.txt` from `feat/adaptive-hybrid-v2` | Run `.venv/bin/pip install -r requirements.txt` |
| `Hybrid model unavailable. Using Inspect V2 ranking until restart.` | `fastembed` is not installed or model download failed offline | Run `.venv/bin/pip install fastembed` (or keep `RANKING_MODE=bm25`) |
| `503` on `/find` (`Tavily is not configured.`) | `TAVILY_API_KEY` missing in `.env` | Set `TAVILY_API_KEY=...` in `.env` (or pass `source.search_url`) |
| `403` on `/inspect` for local URLs | SSRF guard (`validate_safe_fetch_url`) blocks `127.0.0.1` / private IPs by design | Expected security behavior; test with public HTTP(S) URLs |
| `504` on `/inspect` | Target origin exceeded `HTTP_TIMEOUT_SECONDS` | Increase `HTTP_TIMEOUT_SECONDS` in `.env` or retry |
| `404` on `/open` | `slice_id` was not persisted by a prior `/inspect` call, or DB path changed | Run `/inspect` on the URL first and verify `DATABASE_URL` |

---

## 20. Benchmark Alignment Matrix (Hack the Flame 2.0)

| Benchmark Blocker | How `feat/adaptive-hybrid-v2` Addresses It |
| :--- | :--- |
| **1. The whole page comes back** | `/inspect` returns a compact outline (`SliceOutline` with `tokens`), and `/open` returns only the requested `slice_id` instead of a 40,000-token dump. |
| **2. The link doesn't back the claim** | `RankingService` scores sentence-level numeric facts (`factual_prose`), 24-token term proximity, and table row/column support (`_table_support`). |
| **3. Pages can give orders** | `visibility.remove_hidden()` uses `tinycss2` to resolve CSS specificity/`!important` and strip `display:none` / `visibility:hidden\|collapse` text before slicing, recording `injection` warnings. |
| **4. Locked pages look empty** | `FetchService` supports same-host `AccountInfo` form/cookie login without leaking cookies across redirects, and `ExtractionService` emits `login_required` warnings on login shells. |
| **5. Old pages win** | `search_scoring.py` applies freshness decay, demotes legacy `v3.` subdomains, and `RetrievalService` flags superseded pages with `outdated` warnings. |
| **6. Spam looks like an answer** | `search_trust.py` (`assess_source`) and `search_scoring.py` penalize affiliate, promotional, keyword-stuffed, and aggregator domains. |
| **7. Charts and tables get lost** | `ExtractionService` preserves HTML `colspan`/`rowspan` tables as Markdown pipe tables, `comparison_tables()` isolates multi-entity rows from huge tables, and `RankingService` boosts readable tables. |
| **8. Every lookup takes the slow road** | Bounded `httpx` streaming, `asyncio.to_thread` offloading, SQLite `slice_embeddings` caching, and `adaptive` gating (skipping FastEmbed on clear lexical hits) keep typical lookups fast. |
| **9. Everyone gets the same results** | `search_intent.py` expands queries and preferred domains by `role` (`sales`, `security`, `finance`, `engineering`). |
| **10. One answer needs many pages** | Comparative query handling (`vs`/`versus`/`compare`) in `SearchService` rewards coverage of each queried side and host diversity, while `comparison_tables()` handles multi-row evidence. |

---

## 21. Security & SSRF Defense Deep Dive

Because the middleware fetches arbitrary URLs discovered on the open web (or supplied by callers via `url` and `source.search_url`), security is enforced at multiple layers rather than relying on a single regex check.

### 21.1 SSRF & Network Boundary Enforcement (`app/utils/security.py`)

Every outbound HTTP request in `FetchService` and `SuppliedSearchURLProvider` passes through `validate_safe_fetch_url()`:

1. **Scheme Enforcement:** Only `http` and `https` URLs with a valid `netloc` are permitted. Schemes like `file://`, `ftp://`, `gopher://`, or `javascript:` are rejected immediately.
2. **Hostname & DNS Resolution Checks:**
   - Rejects localhost names (`localhost`, `localhost.localdomain`) and resolves DNS records before connecting.
   - Inspects every resolved IPv4 and IPv6 address and rejects:
     - Private ranges (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `fc00::/7`)
     - Loopback addresses (`127.0.0.0/8`, `::1`)
     - Link-local addresses (`169.254.0.0/16`, `fe80::/10`, including cloud metadata IPs such as `169.254.169.254`)
     - Multicast, unspecified (`0.0.0.0`, `::`), and reserved IP blocks
3. **IPv4-Mapped IPv6 & NAT64 Unwrapping:**
   - Unwraps `::ffff:0:0/96` IPv4-mapped IPv6 addresses and `64:ff9b::/96` NAT64-synthesized IPv6 addresses so an attacker or DNS64 resolver cannot smuggle `127.0.0.1` or `169.254.169.254` inside an IPv6 address.
4. **Redirect-Hop Re-Validation:**
   - `FetchService` follows redirects manually up to `http_max_redirects` (`5`) rather than letting `httpx` auto-follow redirects silently.
   - `validate_safe_fetch_url()` runs on **every** redirect `Location` target before the next request is sent, preventing open-redirect SSRF attacks.

### 21.2 Credential & Session Cookie Isolation (`FetchService`)

When `AccountInfo` (`username`, `password`, `login_url`, `cookie`) is supplied by a caller for an authenticated test site:
- `AccountInfo` fields are **never** logged or written to SQLite (`pages`, `slices`, `warnings`, or `BenchmarkTrace`).
- Same-host HTML form login (`_perform_form_login`) verifies that both `login_url` and the `<form action="...">` URL share the exact same host as the target URL and pass `validate_safe_fetch_url()`.
- Explicit `Cookie` headers are attached **only** when `current_host == allowed_auth_host`. If a redirect leaves the origin host, `client.cookies.clear()` is called immediately so session cookies never leak cross-origin.

### 21.3 Static CSS Prompt-Injection Defense (`app/services/visibility.py`)

Web pages can embed hidden instructions (e.g., `display: none`, `visibility: hidden`, `visibility: collapse`, HTML comments, or off-screen styling) designed to hijack an LLM agent reading the extracted text.

`visibility.remove_hidden(soup, hidden_text)` defends against this statically without executing untrusted JavaScript or spawning a headless browser:
- Parses `<style>` blocks (restricted to `media` in `{"", "all", "screen"}`) using `tinycss2.parse_stylesheet(..., skip_comments=True, skip_whitespace=True)`.
- Indexes simple selectors (`#id` specificity `3`, `.class` specificity `2`, `tag` specificity `1`) in a single pass rather than running repeated DOM queries per rule.
- Evaluates inline `style="..."` attributes with specificity `4`.
- Resolves `(important, specificity, source_line, source_column)` precedence for `display` and `visibility` declarations on each DOM element.
- Decomposes any element whose final resolved `display == "none"` or `visibility in {"hidden", "collapse"}` in reverse tree order and records its text in `hidden_text` so `ExtractionService` can emit an `"injection"` warning.

### 21.4 Privacy-Preserving Telemetry (`app/benchmark_trace.py`)

`BenchmarkTrace` ensures local benchmark logs never expose sensitive queries, URLs, credentials, or raw page content:
- Creates `data/benchmark-<timestamp_ns>.jsonl` with restrictive `0o600` file permissions.
- Generates an ephemeral 32-byte random key (`os.urandom(32)`) per process and hashes `query`, `url`, and `slice_id` values with 10-byte keyed `blake2s`.
- Logs only structural metadata (`endpoint`, `status`, `ms`, `bytes`, `warnings` codes, `content_chars`, `kind`, and hashed IDs).

---

## 22. Sequence Diagrams

### 22.1 `POST /find` Flow

```mermaid
sequenceDiagram
    participant Agent
    participant FindAPI as POST /find
    participant SearchSvc as SearchService
    participant Provider as Tavily / Wikipedia / SuppliedURL
    participant Scorer as Scoring & Trust

    Agent->>FindAPI: FindRequest(query, role, freshness, source)
    FindAPI->>SearchSvc: find_sources(...)
    SearchSvc->>Provider: search(query, role)
    Provider-->>SearchSvc: list[RawSearchResult]
    SearchSvc->>Scorer: candidate() + assess_source() + Constraints.adjust()
    Scorer-->>SearchSvc: scored candidates
    SearchSvc->>SearchSvc: bm25_scores() tie-break + diversity & 64 KiB pack
    SearchSvc-->>FindAPI: list[FindResult] (<= 10)
    FindAPI-->>Agent: 200 OK FindResponse
```

### 22.2 `POST /inspect` Flow (Adaptive Hybrid)

```mermaid
sequenceDiagram
    participant Agent
    participant InspectAPI as POST /inspect
    participant FetchSvc as FetchService
    participant Worker as Thread Pool (_process)
    participant RankSvc as RankingService
    participant Hybrid as hybrid.rerank (FastEmbed)
    participant DB as SQLite

    Agent->>InspectAPI: InspectRequest(url, query, account)
    InspectAPI->>FetchSvc: fetch(url) with SSRF checks
    FetchSvc-->>InspectAPI: FetchedPage
    InspectAPI->>Worker: asyncio.to_thread(_process)
    Worker->>Worker: ExtractionService + visibility.remove_hidden() + comparison_tables()
    Worker->>Worker: SlicingService.build_slices()
    Worker->>RankSvc: rank_slices(query, records)
    RankSvc-->>Worker: lexical/evidence ranked slices
    alt needs_semantic_ranking(mode, query, ranked) == True
        Worker->>Hybrid: rerank(query, ranked, db_path, adaptive=...)
        Hybrid->>DB: load/store 384-dim vectors in slice_embeddings
        Hybrid-->>Worker: RRF-fused slice order
    end
    Worker->>DB: save pages, page_aliases, slices, warnings
    Worker->>Worker: _plan() (<= 200 slices, <= 64 KiB)
    Worker-->>InspectAPI: InspectResponse
    InspectAPI-->>Agent: 200 OK InspectResponse
```

### 22.3 `POST /open` Flow

```mermaid
sequenceDiagram
    participant Agent
    participant OpenAPI as POST /open
    participant RetrievalSvc as RetrievalService
    participant Repo as SliceRepository / PageRepository
    participant DB as SQLite

    Agent->>OpenAPI: OpenRequest(url, slice_id)
    OpenAPI->>RetrievalSvc: open_slice(url, slice_id)
    RetrievalSvc->>RetrievalSvc: canonicalize_url(url)
    RetrievalSvc->>Repo: get_slice_with_page(canonical_url, slice_id)
    Repo->>DB: JOIN slices + pages (+ page_aliases)
    DB-->>Repo: (SliceRecord, PageRecord)
    Repo-->>RetrievalSvc: found
    RetrievalSvc->>Repo: get_warnings() + get_latest_by_url()
    RetrievalSvc->>RetrievalSvc: _fit_response_budget() (<= 256 KiB)
    RetrievalSvc-->>OpenAPI: OpenResponse
    OpenAPI-->>Agent: 200 OK OpenResponse
```

---

## 23. Testing & Evaluation Inventory

### 23.1 Contract Tests (`tests/contract/`)
- `tests/contract/test_find_contract.py` — Validates `FindRequest` / `FindResponse` schema compliance, bounds, and error envelopes.
- `tests/contract/test_find_pipeline.py` — Validates `/find` end-to-end provider wiring, SSRF/error status codes, and response structure.
- `tests/contract/test_inspect_contract.py` — Validates `InspectRequest` / `InspectResponse` schema compliance and byte/slice limits.
- `tests/contract/test_open_contract.py` — Validates `OpenRequest` / `OpenResponse` schema compliance, `slice_id` bounds, and `404` behavior.

### 23.2 Unit Tests (`tests/unit/`)
- `tests/unit/test_adaptive.py` — Tests adaptive query generation (`followup_query`, `strong_candidate`, `repeated_hosts`).
- `tests/unit/test_hybrid.py` — Tests `hybrid.rerank`, `slice_embeddings` caching, and `needs_semantic_ranking` routing across `bm25`, `hybrid`, and `adaptive`.
- `tests/unit/test_extraction_quality.py` — Tests HTML/PDF/Markdown extraction quality, table formatting, and noise removal.
- `tests/unit/test_grader_readable.py` — Tests readable evidence formatting and table/prose scoring.
- `tests/unit/test_remaining_evidence.py` — Tests remaining evidence extraction and ranking edge cases.
- `tests/unit/test_inspect_edge_cases.py` — Tests `FetchService` timeouts, `403`s, cookie isolation, large pages, and `200`-slice ranking caps.
- `tests/unit/test_open_repositories.py` — Tests `PageRepository` and `SliceRepository` CRUD, warning deduplication, and alias lookup.
- `tests/unit/test_find_trust_order.py` — Tests trust-based ordering in `/find`.
- `tests/unit/test_search_cache.py` — Tests in-memory `search_cache` TTL expiry, eviction, and copy isolation.
- `tests/unit/test_search_discovery.py` — Tests discovery query rewriting and scoring.
- `tests/unit/test_search_quota_fallback.py` — Tests quota exhaustion fallback to `WikipediaSearchProvider`.
- `tests/unit/test_search_scoring.py` — Tests date normalization, age decay, role scoring, and publisher authority.
- `tests/unit/test_trust_signals.py` — Tests `assess_source` promotional/spam/official signals.
- `tests/unit/test_security.py` — Tests `validate_safe_fetch_url()` SSRF blocking (localhost, private IPs, NAT64) and `/inspect` `403` enforcement.
- `tests/unit/test_url_utils.py` — Tests `canonicalize_url()` scheme/host/port/fragment/query normalization.
- `tests/unit/test_wikipedia_relevance.py` — Tests `WikipediaSearchProvider` subject extraction, `title_key()`, and `title_bonus()`.

### 23.3 Integration Tests (`tests/integration/`)
- `tests/integration/test_inspect_v2.py` — End-to-end Inspect V2 extraction, CSS visibility filtering, comparison tables, and ranking.
- `tests/integration/test_open_endpoint.py` — End-to-end `POST /open` retrieval, `outdated` superseded warnings, and truncation budget checks.
- `tests/integration/test_evidence_versions.py` — Tests multi-version page indexing and evidence version handling.
- `tests/integration/test_grader_readable_open.py` — End-to-end `/inspect` -> `/open` readable evidence verification.
- `tests/integration/test_benchmark_trace.py` — Tests `BenchmarkTrace` JSONL creation, `0o600` permissions, and keyed `blake2s` redaction.
- `tests/integration/test_ui_route.py` — Tests `GET /ui` HTML response.

### 23.4 Benchmark Harnesses (`tests/benchmark/` & `scripts/`)
- `tests/benchmark/find_cases.json` — Offline benchmark cases for `/find`.
- `tests/benchmark/test_find_adaptive.py`, `test_find_benchmark.py`, `test_find_constraints.py`, `test_find_hard.py`, `test_find_load.py`, `test_find_paraphrases.py`, `test_find_reliability.py`, `test_find_trust.py` — Automated regression suites covering paraphrase stability, constraints, trust, load, and provider reliability.
- `scripts/benchmark_inspect.py` — Compares `bm25`, `hybrid`, and `adaptive` ranking modes on Inspect V2.
- `scripts/benchmark_find*.py` & `scripts/audit_readable_evidence.py` — Offline and live evaluation scripts for `/find` and readable evidence quality.
