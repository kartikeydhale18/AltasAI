# Agent-Oriented Web Retrieval Middleware (`agent-search/1`)

A modular FastAPI + SQLite web retrieval engine built for **Hack the Flame 2.0** (`feat/adaptive-hybrid-v2`). Instead of handing AI agents entire 40,000-token web pages, unverified claims, or hidden prompt injections, the middleware provides three contract-driven endpoints (`POST /find`, `POST /inspect`, `POST /open`) plus an interactive web workbench (`GET /ui`).

---

## 1. Installation & Execution

### Prerequisites
- **Python 3.11+** (tested on Python 3.14)
- **Bash & Node.js 22+** (only required if running `scripts/run-benchmark.sh`)
- A **Tavily API key** (`TAVILY_API_KEY`) for live `/find` web search (optional for offline tests or when passing `source.search_url`)

### Step 1: Clone & Create Virtual Environment
```bash
git clone https://github.com/kartikeydhale18/FLAME.git
cd FLAME-hackthon
python3 -m venv .venv
source .venv/bin/activate
```

### Step 2: Install Dependencies
```bash
pip install -r requirements.txt

# Optional (recommended for RANKING_MODE=adaptive or RANKING_MODE=hybrid):
# Installs the CPU ONNX FastEmbed runtime for BAAI/bge-small-en-v1.5
pip install fastembed
```

### Step 3: Configure `.env`
Copy `.env.example` (or create `.env`) in the project root:
```env
APP_HOST=127.0.0.1
APP_PORT=8787
DEBUG=false

TAVILY_API_KEY=your_tavily_api_key_here
DATABASE_URL=sqlite:///./data/agent_retrieval.db

HTTP_TIMEOUT_SECONDS=15.0
HTTP_MAX_RESPONSE_BYTES=15000000
HTTP_MAX_REDIRECTS=5

CACHE_TTL_SECONDS=3600
CACHE_ENABLED=true
RANKING_MODE=adaptive
MAX_FIND_RESULTS=10
MAX_INSPECT_SLICES=200

USER_AGENT=Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36
```
> **Note:** Never commit `.env` to Git. Set `USER_AGENT` with a valid contact/browser string when querying strict origins such as SEC EDGAR.

### Step 4: Start the Server
```bash
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8787 --reload
```
- **Interactive Web UI:** [http://127.0.0.1:8787/ui](http://127.0.0.1:8787/ui)
- **OpenAPI Swagger Docs:** [http://127.0.0.1:8787/docs](http://127.0.0.1:8787/docs)

### Step 5: Run Tests & Benchmark Smoke Check
```bash
# Run the full test suite (contract, unit, integration, benchmark)
.venv/bin/python -m pytest -q

# Run local benchmark smoke check
MODE=check QUERY="Cloudflare Workers pricing" ENGINE_CMD=".venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8787" bash scripts/run-benchmark.sh
```

---

## 2. Project Overview & Goals

Modern AI agents fail on the live web for predictable reasons: full pages blow up context windows, outdated tutorials outrank current docs, affiliate spam mimics real benchmarks, tables/charts collapse into flat text, and hidden CSS text can inject instructions into prompts.

This middleware solves those bottlenecks through a three-stage pipeline:
1. **`POST /find`** — Discovers, filters, and scores URLs with explicit dates (`YYYY-MM-DD`), calibrated trust scores (`0.0–1.0`), and concise reasons (`why`), tailored to `role` (`sales`, `security`, `finance`, `engineering`) and `freshness`.
2. **`POST /inspect`** — Safely fetches a URL with SSRF & redirect validation, removes hidden CSS elements (`tinycss2`), extracts structured sections/tables/charts, builds comparison table views, ranks slices with **Adaptive Hybrid (`BM25Plus` + `FastEmbed` RRF)**, persists them in SQLite, and returns a compact outline (`<= 200` slices, `<= 64 KiB`) + `warnings`.
3. **`POST /open`** — Returns the exact persisted slice content from SQLite by `(url, slice_id)` without re-fetching (`<= 256 KiB`).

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
for newly indexed pages, and the previously stored IDs remain openable.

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
