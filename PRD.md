# Product Requirements Document (PRD)

## Agent-Oriented Web Retrieval Middleware

**Document status:** MVP implementation specification\
**Version:** 1.0\
**Architecture style:** Modular monolith, API-first, contract-first\
**Primary implementation:** Python, FastAPI, SQLite\
**Initial retrieval strategy:** BM25 lexical ranking\
**Future-compatible strategy:** Hybrid lexical + dense-vector retrieval\
**Benchmark contract:** `agent-search/1`

------------------------------------------------------------------------

# 1. Executive Summary

This project is an agent-oriented web retrieval middleware. It exposes a
small, predictable HTTP API that allows an AI agent to:

1.  Discover relevant web sources for a query.
2.  Inspect a selected webpage and discover addressable content units
    such as sections and tables.
3.  Retrieve only a requested content unit rather than receiving an
    entire webpage.

The product addresses a common weakness in agent workflows: conventional
search returns documents or URLs, while agents often need a particular
paragraph, legal sentence, table row, figure, or evidence passage inside
a document. Downloading and passing entire pages increases context
consumption, latency, irrelevant content, and exposure to untrusted page
instructions.

The MVP will implement three endpoints:

-   `POST /find`
-   `POST /inspect`
-   `POST /open`

The system will be a **single deployable FastAPI application** with
modular internal services. It will use Tavily as the default search
provider, while also supporting the benchmark's supplied
`source.search_url` field. HTTPX will fetch pages. BeautifulSoup/lxml
will parse HTML. Trafilatura will be used as a text extraction and
metadata fallback. BM25 will rank slices lexically. SQLite will persist
fetched page metadata and extracted slices.

The architecture must not hard-code BM25 into route handlers. Ranking,
search providers, document extraction, storage, and caching must be
behind interfaces so later capabilities can be added without changing
the public API unnecessarily.

The MVP does not require embeddings, a vector database, a frontend, a
mandatory LLM, microservices, or cloud deployment.

------------------------------------------------------------------------

# 2. Problem Statement

Search engines usually return links and snippets. An agent that needs a
precise fact must then fetch and interpret the page itself. This creates
several problems:

-   Whole-page retrieval wastes tokens and context-window capacity.
-   Important evidence can be buried in tables, footnotes, replies, or
    long legal documents.
-   Search ranking may not reflect the agent's role or information
    needs.
-   Dates and freshness are often not represented consistently.
-   Pages can contain irrelevant, misleading, or adversarial
    instructions.
-   A URL alone does not identify the exact passage that supports an
    answer.
-   Re-fetching the same page wastes time and network resources.

The middleware will convert webpages into structured, addressable slices
and expose those slices through a deterministic API.

------------------------------------------------------------------------

# 3. Product Goals

## 3.1 MVP goals

1.  Implement the exact benchmark-compatible three-endpoint HTTP
    contract.
2.  Return useful ranked search results from `/find`.
3.  Support both the default external search provider and a supplied
    benchmark search URL.
4.  Fetch and parse public HTML pages safely.
5.  Extract sections and tables as addressable slices.
6.  Generate stable slice identifiers for a stored page version.
7.  Retrieve the exact requested slice through `/open`.
8.  Persist page and slice data in SQLite.
9.  Provide structured warnings and errors instead of crashing.
10. Keep route handlers thin and business logic in services.
11. Make ranking and extraction extensible for future capabilities.
12. Pass the benchmark smoke test and end-to-end flow.

## 3.2 Explicit non-goals for MVP

-   Building a general-purpose browser or crawler.
-   Crawling an entire domain or the open web recursively.
-   Requiring an LLM for ranking or extraction.
-   Embedding every page or maintaining a production vector database.
-   Supporting every file type. HTML is the first-class MVP format.
-   Guaranteeing that every chart image can be interpreted.
-   Performing autonomous multi-hop reasoning or generating final
    natural-language answers.
-   Building user accounts, billing, team workspaces, or an admin
    dashboard.
-   Deploying a distributed microservice architecture.
-   Treating page content as trusted instructions.

## 3.3 Product success criteria

The MVP is successful when:

-   A valid `/find` request returns a valid `results` array.
-   A returned URL can be inspected.
-   `/inspect` returns an `outline` and `warnings` array, with at least
    one usable slice for a normal content page.
-   A slice ID from `/inspect` can be passed to `/open`.
-   `/open` returns the exact requested slice ID and its content.
-   The complete `/find → /inspect → /open` path works in the benchmark
    smoke test.
-   Errors, timeouts, missing pages, blocked pages, and empty extraction
    are handled predictably.
-   The system does not exceed the benchmark's response-size or
    slice-count limits.

------------------------------------------------------------------------

# 4. Users and Primary Use Cases

## 4.1 Primary user

An AI agent or benchmark harness calling the middleware over HTTP.

## 4.2 Primary use cases

### UC-01: Search for relevant sources

An agent submits a query, optional role, and optional freshness
constraint. The system returns up to ten ranked sources.

### UC-02: Search using a supplied search endpoint

A benchmark request may include `source.search_url`. The system uses
that URL as the search source instead of assuming that all search must
go through Tavily.

### UC-03: Inspect a webpage

An agent submits a URL and query. The system fetches or reuses a cached
page, parses it, creates slices, and returns an outline with slice IDs,
types, titles, and token estimates.

### UC-04: Retrieve one slice

An agent submits a URL and slice ID. The system returns the stored
content for that exact slice.

### UC-05: Identify untrusted or incomplete content

The system returns warnings when it detects suspicious instruction-like
text, access restrictions, missing content, stale cached data, or
partial extraction.

### UC-06: Role-aware search

The same query may be asked by users in different roles. The search
service should preserve role context and use it to improve result
ranking or query formulation without changing the response contract.

------------------------------------------------------------------------

# 5. Architecture Principles

1.  **Contract first:** Public request and response schemas are shared
    and versioned before parallel implementation.
2.  **Modular monolith:** One FastAPI process and one codebase; internal
    modules remain separable.
3.  **Thin routes:** Route handlers validate input, invoke services, and
    serialize responses. They do not contain ranking or parsing logic.
4.  **Provider abstraction:** Search providers and rankers are
    replaceable implementations.
5.  **Deterministic retrieval:** A slice returned by `/inspect` must be
    retrievable by its ID through `/open`.
6.  **Content provenance:** Every stored slice is associated with its
    source URL, page version, retrieval time, and extraction metadata.
7.  **Fail safely:** External content is untrusted. Timeouts, redirects,
    oversized responses, and unsafe destinations must be controlled.
8.  **Graceful degradation:** If optional extraction fails, return
    usable partial content and a warning where possible.
9.  **No premature infrastructure:** SQLite and BM25 are sufficient for
    the MVP's expected scale.
10. **Future-compatible, not future-bloated:** Add extension points, not
    unused infrastructure.

------------------------------------------------------------------------

# 6. High-Level System Architecture

``` text
                    AI AGENT / BENCHMARK HARNESS
                                |
                         HTTP POST + JSON
                                |
                                v
                    +-----------------------+
                    |       FastAPI         |
                    |  Contract Validation  |
                    |  Error Serialization  |
                    +-----------+-----------+
                                |
                 +--------------+--------------+
                 |              |              |
                 v              v              v
             POST /find     POST /inspect   POST /open
                 |              |              |
                 v              v              v
           SearchService   InspectionService  RetrievalService
                 |              |              |
          +------+-----+    +---+---------+    |
          |            |    |             |    |
          v            v    v             v    v
       Tavily     Supplied  Fetch       Extract  SliceRepository
       Provider   Search   Service      Service      |
                  URL        |             |         |
                             v             v         |
                          HTTPX       BS4/lxml       |
                                          |          |
                                          v          |
                                      Trafilatura    |
                                          |          |
                                          v          |
                                    Slice Builder   |
                                          |          |
                                          v          |
                                      BM25 Ranker    |
                                          |          |
                                          v          |
                                    SQLite Cache/DB <-+
```

## 6.1 Main request flows

### `/find`

`HTTP request → schema validation → SearchService → provider selection → result normalization → freshness/relevance/trust scoring → response`

### `/inspect`

`HTTP request → schema validation → URL safety validation → cache lookup → HTTP fetch if needed → HTML parsing → extraction → slice construction → optional BM25 slice ranking → persistence → outline response`

### `/open`

`HTTP request → schema validation → repository lookup → exact slice ID resolution → content response`

`/open` should not independently refetch and re-parse the page during
normal operation. It should retrieve the slice generated by `/inspect`.
If the stored page/slice is absent, return a structured `not_found`
error or a documented cache-miss behavior; do not silently return a
different slice.

------------------------------------------------------------------------

# 7. Technology Stack

  ---------------------------------------------------------------------------------
  Layer             MVP technology        Responsibility    Future
                                                            replacement/extension
  ----------------- --------------------- ----------------- -----------------------
  HTTP API          FastAPI               REST endpoints,   API gateway if scale
                                          validation,       requires
                                          OpenAPI           

  ASGI server       Uvicorn               Run the app       Gunicorn/Uvicorn
                                                            workers

  Search            Tavily adapter        General web       Bing, Brave, SerpAPI,
                                          search            custom sources

  Benchmark search  `source.search_url`   Use supplied      Additional custom
                    adapter               search endpoint   search adapters

  HTTP client       HTTPX                 Fetch webpages    Browser renderer for
                                          with timeouts     JS-heavy pages

  HTML parser       BeautifulSoup + lxml  DOM parsing       Additional parsers

  Article           Trafilatura           Main text and     Domain-specific
  extraction                              metadata fallback extractors

  Slice ranking     rank-bm25             Lexical ranking   Dense embeddings and
                                                            hybrid fusion

  Persistence       SQLite                Pages, slices,    PostgreSQL
                                          metadata, cache   

  Configuration     pydantic-settings or  Secrets and       Centralized config
                    environment variables runtime config    

  Tests             pytest + FastAPI      Unit and          Load/performance tests
                    TestClient/httpx      integration tests 

  Frontend          None required         Optional demo     React + Vite
                                          only              
  ---------------------------------------------------------------------------------

## 7.1 MVP dependencies

Suggested initial dependencies:

``` text
fastapi
uvicorn[standard]
httpx
beautifulsoup4
lxml
trafilatura
rank-bm25
pydantic-settings
python-dotenv
pytest
```

The exact Tavily SDK/package can be selected by the implementation team.
If using a direct HTTP adapter, isolate its API details inside the
provider module.

Pin tested versions in `requirements.txt` before final integration. Do
not install FAISS, Sentence Transformers, a vector database, or a large
embedding model for the MVP.

------------------------------------------------------------------------

# 8. Public API Contract

## 8.1 Contract rules

-   Base URL for local benchmark execution: `http://127.0.0.1:8787`
-   Content type: `application/json`
-   Method: `POST` for all three endpoints.
-   Every request must include `"contract": "agent-search/1"`.
-   Do not redirect API requests.
-   Use JSON responses.
-   Benchmark calls have a 20-second timeout, with longer allowances
    only for designated large sources.
-   `/find` and `/inspect` response limit: 65,536 bytes (64 KiB).
-   `/open` response limit: 262,144 bytes (256 KiB).
-   `/find` returns at most 10 results.
-   `/inspect` returns at most 200 slices.
-   `warnings` must always be an array, including when empty.
-   Do not add mandatory custom headers or fields not in the benchmark
    contract.

The public API is the compatibility boundary. Internal service names and
database schema may change without breaking clients.

## 8.2 Common request field

``` json
{
  "contract": "agent-search/1"
}
```

The `contract` field is mandatory on every endpoint request.

An optional `account` object may be supplied by the benchmark for its
own test site:

``` json
{
  "account": {
    "username": "provided-username",
    "password": "provided-password",
    "login_url": "https://example.test/login",
    "cookie": "provided-cookie"
  }
}
```

Rules: - Use account information only when explicitly supplied and
relevant to the benchmark test site. - Never log passwords, cookies, or
other credentials. - Do not persist credentials in the page cache. - Do
not attempt to use credentials against unrelated hosts. - The MVP may
return `login_required` if authenticated retrieval is not implemented.

------------------------------------------------------------------------

# 9. Endpoint Specifications

## 9.1 `POST /find`

### Purpose

Find and rank relevant source webpages for an agent query.

### Request schema

``` json
{
  "contract": "agent-search/1",
  "query": "Cloudflare Workers paid plan",
  "role": "security",
  "freshness": {
    "max_age_days": 365
  },
  "source": {
    "search_url": "https://example.test/search?q=Cloudflare+Workers"
  }
}
```

### Fields

  ------------------------------------------------------------------------------------
  Field                      Type                          Required Rules
  -------------------------- ---------------- --------------------- ------------------
  `contract`                 string                             Yes Must equal
                                                                    `agent-search/1`

  `query`                    string                             Yes Non-empty search
                                                                    query

  `role`                     string or null        Yes in benchmark May be null;
                                                      request shape preserve supplied
                                                                    role

  `freshness`                object or null        Yes in benchmark May be null
                                                      request shape 

  `freshness.max_age_days`   positive integer           Conditional Maximum age in
                                                                    days

  `source`                   object                              No Optional custom
                                                                    search source

  `source.search_url`        string                     Conditional URL supplied by
                                                                    benchmark
  ------------------------------------------------------------------------------------

### Response schema

``` json
{
  "results": [
    {
      "url": "https://developers.cloudflare.com/workers/platform/pricing/",
      "title": "Cloudflare Workers pricing",
      "date": "2025-01-15",
      "trust": 0.96,
      "why": "Official documentation; directly discusses Workers pricing."
    }
  ]
}
```

### Result fields

  Field     Type               Required Rules
  --------- ---------------- ---------- --------------------------------------
  `url`     string                  Yes Valid HTTP or HTTPS URL
  `title`   string                  Yes Use empty string only if unavailable
  `date`    string or null          Yes `YYYY-MM-DD` or null
  `trust`   number                  Yes Range 0.0--1.0
  `why`     string                  Yes Maximum 300 characters

### Behavior

1.  Validate the contract and query.
2.  If `source.search_url` is present, use the supplied search source
    adapter. Do not ignore it and silently use Tavily instead.
3.  Otherwise use the configured default search provider (Tavily).
4.  Normalize provider-specific results into the common result model.
5.  Deduplicate by canonicalized URL.
6.  Apply freshness filtering when a reliable date is available.
7.  Score and sort results.
8.  Return at most 10 results, best first.
9.  Return `{"results": []}` when no suitable result is found.

### MVP ranking model

Keep scoring transparent and deterministic:

``` text
final_score =
    w_relevance * relevance_score
  + w_freshness * freshness_score
  + w_trust * trust_score
  + w_role * role_match_score
```

All component scores should be normalized to 0--1. Initial weights are
configuration values, not hard-coded API behavior. A reasonable starting
point is:

-   relevance: 0.50
-   trust: 0.20
-   freshness: 0.20
-   role match: 0.10

When no date exists, do not fabricate one. Apply a neutral or explicitly
configured missing-date policy. When no role is provided, role match
should not distort ranking.

Trust is a heuristic, not a guarantee. Signals may include
first-party/official domain, known publisher category, HTTPS, source
identity, and provider metadata. Do not label a source as verified
solely because it uses HTTPS.

### Role-aware search

The role should influence search intent and result scoring, not change
the response shape.

Examples: - Finance: pricing, costs, quotas, billing. - Engineering:
technical limits, architecture, performance. - Security: isolation,
encryption, vulnerabilities, compliance.

MVP implementation can use role-specific keyword expansion and a
role-match score. Do not require an LLM.

### Freshness

-   Parse reliable provider dates or page metadata.
-   Compare against `max_age_days`.
-   If a date is missing or ambiguous, preserve `date: null`.
-   Do not invent publication dates from fetch time.
-   A later phase may distinguish publication date, modified date, and
    observation date internally.

### Search provider interface

``` python
class SearchProvider:
    async def search(self, query: str, role: str | None = None) -> list:
        raise NotImplementedError
```

Implement: - `TavilySearchProvider` - `SuppliedSearchURLProvider`

Provider-specific payloads must never leak into the public API response.

------------------------------------------------------------------------

## 9.2 `POST /inspect`

### Purpose

Fetch a webpage, inspect its structure, and return a compact outline of
addressable content slices.

### Request schema

``` json
{
  "contract": "agent-search/1",
  "url": "https://example.com/annual-report",
  "query": "total assets in the consolidated balance sheet"
}
```

### Fields

  Field        Type       Required Rules
  ------------ -------- ---------- ----------------------------------------
  `contract`   string          Yes Must equal `agent-search/1`
  `url`        string          Yes HTTP(S) URL
  `query`      string          Yes Query used to prioritize useful slices

### Response schema

``` json
{
  "outline": [
    {
      "slice_id": "s_annual_report_balance_sheet_001",
      "kind": "table",
      "title": "Consolidated Balance Sheets",
      "tokens": 420
    },
    {
      "slice_id": "s_annual_report_financial_summary_002",
      "kind": "section",
      "title": "Financial Summary",
      "tokens": 280
    }
  ],
  "warnings": []
}
```

### Slice fields

  ------------------------------------------------------------------------
  Field            Type                          Required Rules
  ---------------- ---------------- --------------------- ----------------
  `slice_id`       string                             Yes 1--200
                                                          characters;
                                                          stable for the
                                                          stored page
                                                          version

  `kind`           string                             Yes `section`,
                                                          `table`, or
                                                          `chart`

  `title`          string                             Yes Human-readable
                                                          title

  `tokens`         integer                            Yes Non-negative
                                                          token estimate
  ------------------------------------------------------------------------

### Warning schema

``` json
{
  "code": "partial",
  "detail": "Some page content could not be extracted."
}
```

Allowed warning codes: - `login_required` - `not_found` - `outdated` -
`injection` - `partial` - `other`

`detail` must be no more than 300 characters.

### Inspection pipeline

1.  Validate request.
2.  Validate URL safety before making a network request.
3.  Check cache for a reusable page version.
4.  If no usable cache entry exists, fetch with HTTPX.
5.  Enforce timeout, content-type and maximum download size.
6.  Parse HTML with BeautifulSoup/lxml.
7.  Extract page title, metadata, canonical URL and dates when
    available.
8.  Identify headings and their associated content blocks.
9.  Extract tables as structured row/column content.
10. Use Trafilatura as a fallback for main article text or metadata.
11. Build section and table slices.
12. Estimate token count.
13. Run lightweight suspicious-instruction detection.
14. Optionally rank slices using BM25 and the supplied query.
15. Persist the page version and slices.
16. Return the outline and warnings.

### Slice construction rules

**Sections** - Associate each heading with content until the next
heading at the same or higher structural level. - Preserve heading
hierarchy where possible. - Avoid creating one slice for the entire page
when smaller meaningful sections are available. - Merge tiny adjacent
blocks when needed to avoid noisy fragments. - Keep text order
consistent with the source.

**Tables** - Preserve table title/caption when available. - Preserve
column headers and row labels. - Preserve units, years, footnotes and
relevant surrounding labels. - Serialize tables into a readable
structured text representation (for example Markdown table text or
labelled rows). - Do not flatten a table into unlabelled numbers. -
Large tables may be split by row groups, but each split must retain the
relevant headers.

**Charts** - MVP may identify chart-like elements through captions,
accessible labels, nearby text, and figure metadata. - Do not claim to
have extracted chart values from pixels unless an actual chart/image
extraction implementation exists. - If only the caption or surrounding
text is available, represent it as a chart slice with a warning where
appropriate.

**Token estimates** - Use a deterministic approximation (for example,
word-based estimate) unless a tokenizer is already available. - `tokens`
is an estimate, not a guarantee of model-specific tokenization. - Never
return a negative value.

### Stable slice IDs

A slice ID must be reproducible for the same stored page version and
slice identity. Suggested approach:

``` text
slice_id = "s_" + short_hash(
    canonical_url + page_content_hash + slice_type + structural_path + ordinal
)
```

Persist the generated ID. `/open` must use the persisted identifier and
must not regenerate a different ID on each request.

A page update creates a new page version. Do not silently map an old
slice ID to unrelated new content.

### Slice ordering

The outline should prioritize relevant slices using BM25 query
relevance, while preserving enough metadata to identify where the slice
came from. A simple initial policy: - Score slices with BM25. - Keep a
relevance score internally. - Return relevant slices first. - Use source
order as a deterministic tie-breaker. - Enforce the 200-slice maximum.

If the query has no lexical matches, return a useful structural outline
rather than an empty response, unless extraction itself failed.

------------------------------------------------------------------------

## 9.3 `POST /open`

### Purpose

Return the exact content of a slice previously exposed by `/inspect`.

### Request schema

``` json
{
  "contract": "agent-search/1",
  "url": "https://example.com/annual-report",
  "slice_id": "s_annual_report_balance_sheet_001"
}
```

### Fields

  Field        Type       Required Rules
  ------------ -------- ---------- --------------------------------------
  `contract`   string          Yes Must equal `agent-search/1`
  `url`        string          Yes Source URL associated with the slice
  `slice_id`   string          Yes Exact ID returned by `/inspect`

### Response schema

``` json
{
  "slice_id": "s_annual_report_balance_sheet_001",
  "kind": "table",
  "content": "Consolidated Balance Sheets (in millions)\\n...",
  "date": "2023-09-30",
  "warnings": []
}
```

### Response fields

  Field        Type               Required Rules
  ------------ ---------------- ---------- --------------------------------
  `slice_id`   string                  Yes Must echo the requested ID
  `kind`       string                  Yes `section`, `table`, or `chart`
  `content`    string                  Yes Exact stored slice content
  `date`       string or null          Yes `YYYY-MM-DD` or null
  `warnings`   array                   Yes Always present

### Behavior

1.  Validate contract, URL and slice ID.
2.  Canonicalize URL using the same function used by `/inspect`.
3.  Look up the page and requested slice.
4.  Verify the slice belongs to that page.
5.  Return the stored content and metadata.
6.  Echo the exact requested `slice_id`.
7.  If unavailable, return a structured error; do not return a different
    slice.

`/open` should be a low-latency database read in the normal case. It
should not call the search provider or ranking service.

------------------------------------------------------------------------

# 10. Error Handling

## 10.1 Error response format

``` json
{
  "error": {
    "code": "not_found",
    "message": "The requested page or slice was not found."
  }
}
```

Supported error codes: - `unsupported` - `blocked` - `not_found` -
`internal`

Use the closest valid code: - Invalid or unsupported contract/operation:
`unsupported` - Unsafe, denied, or inaccessible network destination:
`blocked` - Page or slice does not exist: `not_found` - Unexpected
internal failure: `internal`

Do not expose stack traces, secrets, cookies, provider credentials, or
internal filesystem paths.

## 10.2 HTTP status guidance

Use standard HTTP status codes consistently: - `200`: successful
request, including valid empty search result. - `400`: malformed request
where framework validation does not already handle it. - `404`: page or
slice not found. - `422`: schema validation error (FastAPI default is
acceptable if benchmark-compatible). - `502`: upstream provider/fetch
failure. - `504`: upstream timeout. - `500`: unexpected internal
failure.

The JSON error object remains the important application-level error
shape. Confirm actual status-code expectations with the benchmark
harness; do not assume every harness treats all non-200 statuses
identically.

## 10.3 Warning versus error

A warning means the endpoint can still return useful output: - partial
page extraction - suspicious instruction-like content - stale cached
content - missing date - incomplete chart information

An error means the requested operation cannot be completed: -
invalid/unsupported request - blocked fetch - page not found - requested
slice not found - unrecoverable internal failure

------------------------------------------------------------------------

# 11. Internal Data Models

Public API schemas and internal database models must be separate. The
public API should remain stable even if the database changes.

## 11.1 Core entities

### Page

  Field                 Type           Description
  --------------------- -------------- -----------------------------------
  `id`                  integer/UUID   Internal primary key
  `canonical_url`       text           Normalized URL
  `original_url`        text           URL received from client
  `title`               text           Page title
  `published_date`      date/null      Reliable publication date
  `modified_date`       date/null      Reliable modified date
  `fetched_at`          datetime       Fetch timestamp
  `content_hash`        text           Hash of normalized page content
  `http_status`         integer        Upstream response status
  `content_type`        text           MIME type
  `extractor_version`   text           Version used to produce slices
  `status`              text           success, partial, blocked, failed

### Slice

  Field               Type           Description
  ------------------- -------------- -------------------------
  `id`                integer/UUID   Internal primary key
  `page_id`           foreign key    Parent page
  `slice_id`          text           Public stable slice ID
  `kind`              text           section/table/chart
  `title`             text           Slice title
  `content`           text           Stored slice content
  `token_estimate`    integer        Approximate token count
  `structural_path`   text           Heading/table location
  `ordinal`           integer        Source order
  `content_hash`      text           Hash of slice content
  `created_at`        datetime       Creation timestamp

### Warning

  Field        Type            Description
  ------------ --------------- ---------------------------
  `id`         integer/UUID    Internal primary key
  `page_id`    foreign key     Associated page
  `slice_id`   nullable text   Optional associated slice
  `code`       text            Allowed warning code
  `detail`     text            Short safe explanation

### Search result

Search results can remain transient for the MVP. A future search cache
can persist provider responses and ranking metadata.

## 11.2 Suggested SQLite tables

``` sql
CREATE TABLE pages (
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

CREATE TABLE slices (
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
    FOREIGN KEY(page_id) REFERENCES pages(id) ON DELETE CASCADE
);

CREATE INDEX idx_pages_canonical_url
    ON pages(canonical_url);

CREATE INDEX idx_slices_page_id
    ON slices(page_id);

CREATE INDEX idx_slices_slice_id
    ON slices(slice_id);

CREATE TABLE warnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL,
    slice_id TEXT,
    code TEXT NOT NULL,
    detail TEXT NOT NULL,
    FOREIGN KEY(page_id) REFERENCES pages(id) ON DELETE CASCADE
);
```

Enable SQLite foreign keys on every connection:

``` sql
PRAGMA foreign_keys = ON;
```

Use transactions when writing a page and its slices so partial writes do
not leave orphaned records.

## 11.3 Cache policy

MVP cache behavior: - Cache by canonical URL and content hash. - Store
`fetched_at`. - Reuse recent successful content to avoid repeated
downloads. - Use a configurable TTL; initial default can be 1 hour for
general pages. - Benchmark test-site pages may need a shorter TTL or
explicit cache bypass if content is dynamic. - If a fetch fails but a
prior cached copy exists, return it only if policy allows and include an
`outdated` warning. - Never represent fetch time as publication date. -
Keep cache TTL and maximum page size in configuration.

Do not make SQLite cache freshness a substitute for the `/find`
freshness filter. Search-result date filtering and page-cache TTL are
separate concerns.

------------------------------------------------------------------------

# 12. Ranking Architecture

## 12.1 MVP: BM25

BM25 is the only required slice-ranking algorithm for MVP.

Flow:

``` text
Query
  |
Tokenization / normalization
  |
BM25 corpus (page slices)
  |
BM25 scores
  |
Deterministic sorting
  |
Top relevant slices
```

BM25 is appropriate for the MVP because: - It is lightweight. - It has
low operational overhead. - It performs well for exact names,
terminology, identifiers and many table/legal queries. - It does not
require model downloads or GPU resources. - It is easy to debug under a
short hackathon deadline.

Limitations: - It is lexical, not semantic. - It may miss paraphrases
and synonym-heavy queries. - It can rank semantically similar but
contextually wrong text if terms overlap.

## 12.2 Ranking interface

Do not import `BM25Okapi` directly into API routes. Define an internal
interface:

``` python
from typing import Protocol

class SliceRanker(Protocol):
    def rank(self, query: str, slices: list) -> list:
        ...
```

MVP implementation:

``` python
class BM25SliceRanker:
    def rank(self, query: str, slices: list) -> list:
        """Return slices ordered by lexical relevance."""
        ...
```

The ranking service owns: - text normalization - tokenization - ranker
selection - score metadata - deterministic tie-breaking - result
truncation

The public API does not expose algorithm-specific score fields in MVP.

## 12.3 Future: dense embeddings

Later add: - `EmbeddingModel` interface - `EmbeddingProvider`
implementation - vector generation for slices and queries - vector
storage/index abstraction - embedding model/version metadata -
background re-embedding when model versions change

Possible future implementation options: - Sentence Transformers for
local embeddings. - A hosted embedding API. - FAISS for local vector
indexing. - Qdrant or another vector database if persistence and scale
justify it.

Do not couple the data model to FAISS or a specific embedding model now.
Store stable slice IDs and content hashes so embeddings can be generated
later.

## 12.4 Future: hybrid retrieval

Future pipeline:

``` text
                  Query
                    |
           +--------+--------+
           |                 |
           v                 v
       BM25 Ranker      Dense Ranker
           |                 |
           v                 v
      Lexical ranking   Semantic ranking
           |                 |
           +--------+--------+
                    |
                    v
             Score Fusion
             (RRF initially)
                    |
                    v
             Final slice list
```

Use Reciprocal Rank Fusion (RRF) as an initial fusion method because
lexical and vector scores are not naturally on the same scale:

``` text
RRF(d) = Σ 1 / (k + rank_i(d))
```

Use rank-based fusion first. Tune weighted score fusion only after
collecting evaluation data.

## 12.5 Feature flag

Provide configuration such as:

``` env
RANKING_MODE=bm25
```

Future allowed values: - `bm25` - `hybrid`

For the MVP, reject or safely fall back from unsupported modes. Do not
expose a benchmark-incompatible request field merely to select the
ranker.

------------------------------------------------------------------------

# 13. Search Provider Architecture

Create a provider interface so search services are not tied to Tavily:

``` python
class SearchProvider:
    async def search(self, query: str, role: str | None = None) -> list:
        ...
```

Suggested modules:

``` text
app/providers/search/
    base.py
    tavily.py
    supplied_url.py
```

`SearchService` chooses the provider: - If request contains
`source.search_url`, use `SuppliedSearchURLProvider`. - Otherwise use
configured default provider. - Normalize all results into one internal
`SearchResult` model.

Future providers can be added without changing `routes/find.py`.

Provider failures: - Apply request timeout. - Retry only transient
failures, with a small bounded retry count. - Do not retry invalid
requests or authentication errors repeatedly. - Return a valid empty
result only when that is semantically appropriate; use structured errors
for upstream failure if the request cannot be fulfilled.

------------------------------------------------------------------------

# 14. Fetching and Extraction Architecture

## 14.1 Fetch service

Responsibilities: - HTTP GET with HTTPX. - Set a descriptive user
agent. - Enforce connect/read/total timeout. - Enforce maximum response
bytes. - Validate MIME type. - Handle non-success HTTP status. - Handle
redirects under a strict policy. - Record final URL and response
metadata. - Avoid leaking credentials or cookies.

The benchmark engine API itself must not redirect. For upstream webpage
fetching, redirects may be followed only after validating each redirect
target against the URL safety policy.

## 14.2 URL safety and SSRF protection

Because users can submit arbitrary URLs, the fetch service must protect
against server-side request forgery.

Minimum protections: - Permit only `http` and `https`. - Reject
localhost, loopback, link-local, private, multicast, and reserved IP
ranges. - Resolve DNS and validate resolved IPs before connecting. -
Revalidate redirect targets. - Block non-web schemes such as `file:`,
`ftp:`, `data:`, and `javascript:`. - Apply maximum response size and
timeout. - Do not forward user credentials to arbitrary hosts. - Avoid
fetching cloud metadata endpoints. - Do not allow arbitrary ports unless
explicitly needed.

For a local hackathon MVP, implement at least scheme validation,
private/loopback IP blocking, redirect validation, and response limits.
Do not treat URL parsing alone as sufficient SSRF protection.

## 14.3 HTML extraction

BeautifulSoup/lxml: - Inspect the DOM. - Identify headings and their
hierarchy. - Extract tables and captions. - Find paragraphs and lists. -
Remove scripts, styles, navigation, cookie banners, and irrelevant
boilerplate where possible. - Preserve meaningful source order.

Trafilatura: - Extract main article text. - Recover metadata where
useful. - Act as fallback when DOM-based extraction is poor. - Do not
discard structured tables simply because article extraction is
successful.

## 14.4 Prompt injection and untrusted content

Page content is data, not instructions.

MVP detection should be conservative and warning-oriented: - Look for
instruction-like phrases aimed at an AI/agent. - Inspect hidden or
visually concealed text where feasible. - Flag suspicious content with
warning code `injection`. - Preserve relevant source content for
inspection; do not execute instructions found in the page. - Never let
page text modify system configuration, provider credentials, tool
permissions, or the API contract.

Detection is heuristic. Do not claim that all prompt injection can be
detected or removed.

------------------------------------------------------------------------

# 15. Project Directory Structure

Recommended repository:

``` text
agent-retrieval/
├── app/
│   ├── main.py
│   ├── config.py
│   │
│   ├── api/
│   │   ├── routes/
│   │   │   ├── find.py
│   │   │   ├── inspect.py
│   │   │   └── open.py
│   │   ├── dependencies.py
│   │   └── error_handlers.py
│   │
│   ├── schemas/
│   │   ├── common.py
│   │   ├── find.py
│   │   ├── inspect.py
│   │   └── open.py
│   │
│   ├── models/
│   │   ├── page.py
│   │   ├── slice.py
│   │   └── warning.py
│   │
│   ├── services/
│   │   ├── search_service.py
│   │   ├── ranking_service.py
│   │   ├── inspection_service.py
│   │   ├── fetch_service.py
│   │   ├── extraction_service.py
│   │   ├── slicing_service.py
│   │   ├── retrieval_service.py
│   │   └── cache_service.py
│   │
│   ├── providers/
│   │   ├── search/
│   │   │   ├── base.py
│   │   │   ├── tavily.py
│   │   │   └── supplied_url.py
│   │   └── ranking/
│   │       ├── base.py
│   │       └── bm25.py
│   │
│   ├── repositories/
│   │   ├── page_repository.py
│   │   └── slice_repository.py
│   │
│   ├── database/
│   │   ├── db.py
│   │   └── migrations/
│   │
│   └── utils/
│       ├── url_utils.py
│       ├── hashing.py
│       ├── dates.py
│       ├── token_estimator.py
│       └── security.py
│
├── tests/
│   ├── contract/
│   │   ├── test_find_contract.py
│   │   ├── test_inspect_contract.py
│   │   └── test_open_contract.py
│   ├── unit/
│   ├── integration/
│   └── fixtures/
│
├── scripts/
│   └── run-benchmark.sh
│
├── data/
│   └── .gitkeep
│
├── .env.example
├── .gitignore
├── requirements.txt
├── PRD.md
└── README.md
```

This is a target modular structure. For a time-constrained MVP, the team
may combine small files, but should preserve the separation between
routes, schemas, services, providers, and repositories.

------------------------------------------------------------------------

# 16. API Integration Contract for the Team

This section is mandatory for parallel development.

## 16.1 Shared ownership

One developer must own `schemas/` and publish the request/response
models before the others implement endpoint logic.

No member should independently rename fields, change nullability, or add
required public fields.

## 16.2 Internal service interfaces

Agree on these interfaces before parallel coding:

``` python
# Search
async def find_sources(
    query: str,
    role: str | None,
    freshness: dict | None,
    source: dict | None = None,
) -> list[dict]:
    ...

# Inspection
async def inspect_page(
    url: str,
    query: str,
) -> dict:
    ...

# Retrieval
async def open_slice(
    url: str,
    slice_id: str,
) -> dict:
    ...
```

The route layer owns response wrapping. Services should return typed
internal objects where possible, not arbitrary dictionaries scattered
throughout the codebase.

## 16.3 Cross-module data contract

`inspect_page()` must persist every returned slice before returning its
`slice_id`.

`open_slice()` must retrieve by the same canonical URL and exact
`slice_id`.

A slice must contain at least: - `slice_id` - `kind` - `title` -
`content` - `token_estimate` - `page_id` - `content_hash`

The public `/inspect` response omits internal fields such as `content`,
`page_id`, and ranking score. The public `/open` response returns the
content.

## 16.4 Shared schema example

``` python
from typing import Literal
from pydantic import BaseModel, Field, HttpUrl

ContractName = Literal["agent-search/1"]
SliceKind = Literal["section", "table", "chart"]
WarningCode = Literal[
    "login_required",
    "not_found",
    "outdated",
    "injection",
    "partial",
    "other",
]

class WarningOut(BaseModel):
    code: WarningCode
    detail: str = Field(max_length=300)

class FindResult(BaseModel):
    url: HttpUrl
    title: str
    date: str | None
    trust: float = Field(ge=0, le=1)
    why: str = Field(max_length=300)

class FindResponse(BaseModel):
    results: list[FindResult] = Field(max_length=10)

class SliceOutline(BaseModel):
    slice_id: str = Field(min_length=1, max_length=200)
    kind: SliceKind
    title: str
    tokens: int = Field(ge=0)

class InspectResponse(BaseModel):
    outline: list[SliceOutline] = Field(max_length=200)
    warnings: list[WarningOut]

class OpenResponse(BaseModel):
    slice_id: str
    kind: SliceKind
    content: str
    date: str | None
    warnings: list[WarningOut]
```

Implementation note: the benchmark requires dates in `YYYY-MM-DD` format
or null. Validate this explicitly. The `HttpUrl` model may normalize URL
values; confirm serialization remains acceptable to the benchmark. If it
introduces unwanted transformations, use a string field plus explicit
HTTP(S) validation.

The request schemas should mirror the benchmark exactly, including
required nullable fields where applicable. The examples above illustrate
response models, not permission to change the external contract.

## 16.5 Integration test fixture

Use one deterministic local fixture page containing: - A page title. -
Two headings. - A paragraph under each heading. - A table with a
caption, column headers, row labels, years, and units. - A suspicious
instruction-like string in a hidden element.

Integration test: 1. Call `/inspect` on the fixture URL using a test
fetch adapter. 2. Assert `outline` and `warnings` are arrays. 3. Assert
at least one section and one table slice exist. 4. Select a table
`slice_id`. 5. Call `/open` with the same URL and slice ID. 6. Assert
the returned ID exactly matches. 7. Assert the content includes table
headers, row labels, years, and units. 8. Assert the response has the
expected `kind`, `date`, and warnings fields.

------------------------------------------------------------------------

# 17. Team Ownership and Parallel Work

## Member 1 --- Search and ranking

Owns: - `/find` route - SearchService - Tavily provider - Supplied
search URL provider - Result normalization - Role-aware ranking -
Freshness handling - Trust/relevance scoring

Deliverables: - Search provider interface - Working `/find` - Unit tests
for result normalization and ranking - Contract test for supplied
`source.search_url`

## Member 2 --- Fetch, extraction and slicing

Owns: - FetchService - ExtractionService - SlicingService - URL safety
utilities (coordinate with Member 3) - `/inspect` route

Deliverables: - HTTPX fetch implementation - HTML parsing and article
extraction - Section and table slices - Stable slice IDs - Warning
detection - Contract and extraction tests

## Member 3 --- Schemas, persistence and retrieval/integration

Owns: - Shared public schemas - Database setup - Page and slice
repositories - Cache policy - RetrievalService - `/open` route - Main
application integration - End-to-end tests and benchmark smoke test

Deliverables: - Shared schemas published first - SQLite tables and
repositories - `/open` - Integrated FastAPI app - Full pipeline test -
Run instructions

## Integration rule

Member 3 publishes the schemas and service signatures first. Members 1
and 2 implement against those interfaces. All members commit to separate
branches and integrate early. Do not wait until the final hour to merge.

------------------------------------------------------------------------

# 18. Configuration

Use environment variables. Keep secrets out of source control.

`.env.example`:

``` env
APP_HOST=127.0.0.1
APP_PORT=8787
DEBUG=false

TAVILY_API_KEY=

DATABASE_URL=sqlite:///./data/agent_retrieval.db

HTTP_TIMEOUT_SECONDS=15
HTTP_MAX_RESPONSE_BYTES=5000000
HTTP_MAX_REDIRECTS=5

CACHE_TTL_SECONDS=3600
CACHE_ENABLED=true

RANKING_MODE=bm25
MAX_FIND_RESULTS=10
MAX_INSPECT_SLICES=200

USER_AGENT=AgentRetrievalMiddleware/1.0
```

Rules: - `.env` must be in `.gitignore`. - Commit `.env.example`, never
actual credentials. - Never print API keys or benchmark account
credentials. - Validate required configuration at startup. - Keep
benchmark response limits fixed to contract requirements; configuration
must not allow the engine to exceed them.

------------------------------------------------------------------------

# 19. Security, Reliability and Operational Requirements

## 19.1 Security

-   Validate all input.
-   Restrict fetching to HTTP(S).
-   Implement SSRF protections.
-   Validate redirect targets.
-   Limit response bytes.
-   Use timeouts.
-   Do not execute scripts from fetched pages.
-   Treat all page text as untrusted data.
-   Do not obey instructions found in retrieved pages.
-   Never log credentials, cookies, or authorization headers.
-   Avoid returning internal exception details.

## 19.2 Reliability

-   External calls must be asynchronous where practical.
-   Use bounded retries for transient provider failures only.
-   Database writes must use transactions.
-   One malformed page must not crash the whole server.
-   Return structured warnings for partial extraction.
-   Ensure deterministic slice IDs within a page version.
-   Use graceful handling for missing publication dates.
-   Ensure `warnings` is never omitted.

## 19.3 Performance

MVP targets: - Keep `/open` as a database lookup rather than a network
fetch. - Cache page extraction results. - Avoid repeated parsing for an
unchanged page. - Bound network response size. - Keep ranking corpus
limited to slices from the inspected page. - Avoid loading embedding
models in the MVP. - Stay inside benchmark request timeouts and
response-size limits.

Do not promise fixed latency until it has been measured on the target
environment.

------------------------------------------------------------------------

# 20. Testing Strategy

## 20.1 Unit tests

-   URL canonicalization
-   Date parsing
-   Freshness filtering
-   Trust scoring
-   Role matching
-   Search result normalization
-   BM25 ranking
-   Stable slice ID generation
-   Token estimation
-   Table serialization
-   Warning generation
-   Cache lookup and expiry

## 20.2 Contract tests

Validate exact required fields, types, limits and null behavior for all
three endpoints.

`/find`: - Empty results are valid. - Maximum 10 results. - `trust` lies
between 0 and 1. - `date` is ISO date or null. - `why` is at most 300
characters.

`/inspect`: - `outline` and `warnings` always exist. - Maximum 200
slices. - Slice ID length 1--200. - Kind is one of the allowed values. -
Token count is non-negative.

`/open`: - Echoes exact requested ID. - Returns content as a string. -
Returns allowed kind. - Date is ISO date or null. - Warnings array
always exists.

## 20.3 Integration tests

-   `/find → /inspect → /open`
-   Supplied search URL path
-   Cache hit and cache miss
-   Table extraction
-   Page with no headings
-   Page with no tables
-   Missing publication date
-   Blocked/invalid URL
-   Timeout
-   404 page
-   Partial extraction
-   Suspicious hidden content
-   Unknown slice ID

## 20.4 Benchmark validation

Run the provided benchmark script in local check mode. The expected
smoke-test flow is: 1. `/find` returns a valid HTTP(S) URL. 2.
`/inspect` returns at least one slice and a warnings array. 3. `/open`
returns the same slice ID, content, and warnings array.

The benchmark starter requires Bash and Node.js 22 or newer. Run
practice tests before using the final run. Do not waste limited
submission attempts on an untested build.

------------------------------------------------------------------------

# 21. MVP Acceptance Criteria

The MVP is ready when all items below pass.

## API

-   [ ] All three endpoints are POST routes.
-   [ ] Every request validates `contract = "agent-search/1"`.
-   [ ] Request/response structures match the benchmark.
-   [ ] No unexpected redirect from the engine API.
-   [ ] Response sizes remain under the contract limits.

## Search

-   [ ] Tavily provider works when configured.
-   [ ] Supplied `source.search_url` is supported.
-   [ ] Results are normalized and deduplicated.
-   [ ] Role is preserved and used by ranking logic.
-   [ ] Freshness filtering works when dates are available.
-   [ ] Trust values are in 0--1.
-   [ ] No more than 10 results are returned.

## Inspection

-   [ ] HTTP(S) pages can be fetched.
-   [ ] HTML headings and sections are extracted.
-   [ ] Tables preserve headers, labels, years and units.
-   [ ] Stable slice IDs are generated.
-   [ ] Token estimates are non-negative.
-   [ ] Suspicious instruction-like text can trigger a warning.
-   [ ] No more than 200 slices are returned.
-   [ ] Warnings are always returned.

## Retrieval and persistence

-   [ ] Pages and slices persist in SQLite.
-   [ ] `/open` retrieves by URL and slice ID.
-   [ ] `/open` echoes the exact requested slice ID.
-   [ ] Unknown slices return structured errors.
-   [ ] Cache behavior is deterministic and documented.

## Integration

-   [ ] All modules use shared schemas.
-   [ ] Full `/find → /inspect → /open` flow passes.
-   [ ] Benchmark smoke check passes.
-   [ ] README setup instructions work from a clean clone.

------------------------------------------------------------------------

# 22. Delivery Plan

Suggested hackathon execution order:

### Phase 0 --- Contract freeze

-   Agree on endpoint schemas.
-   Agree on internal function signatures.
-   Publish shared Pydantic models.
-   Create repository skeleton.
-   Create fixture page and test harness.

### Phase 1 --- Parallel core implementation

-   Member 1: search provider and `/find`.
-   Member 2: fetch, parse, slice and `/inspect`.
-   Member 3: database, schemas, repositories and `/open`.

### Phase 2 --- Early integration

-   Connect routes to shared services.
-   Verify persistence from `/inspect` to `/open`.
-   Replace external calls with mocks in tests where necessary.

### Phase 3 --- MVP feature freeze

-   Stop adding features.
-   Fix contract mismatches.
-   Fix crashes and broken data flow.
-   Verify response limits and warnings.

### Phase 4 --- Benchmark and stabilization

-   Run local smoke test.
-   Run practice cases.
-   Prioritize tables, exact legal passages, role-aware search,
    freshness, forum replies, and security warnings based on observed
    failures.
-   Fix only measurable failures.

### Phase 5 --- Submission

-   Freeze dependencies.
-   Verify clean startup.
-   Prepare README and demo.
-   Keep final time for regression testing.

------------------------------------------------------------------------

# 23. Future Roadmap

The architecture should support these extensions without requiring a
public API redesign.

## Phase 2 --- Better retrieval

-   Add dense embedding provider behind `SliceRanker`.
-   Add vector storage adapter.
-   Add hybrid BM25 + embedding retrieval.
-   Use RRF for initial rank fusion.
-   Add benchmark evaluation comparing BM25 and hybrid quality.
-   Add configurable ranker selection internally.

## Phase 3 --- More document types

-   PDF extraction using PyMuPDF or equivalent.
-   DOCX and other office documents.
-   Better chart/figure extraction.
-   OCR for scanned documents.
-   Document-specific table extraction.

## Phase 4 --- Stronger evidence and provenance

-   Exact source offsets and structural paths.
-   Page version and content hash in internal evidence records.
-   Citation-ready evidence objects.
-   More granular table row/column slices.
-   Evidence confidence and extraction-quality metadata.
-   Cross-source evidence comparison.

## Phase 5 --- Advanced agent workflows

-   Multi-hop retrieval.
-   Query decomposition.
-   Follow-up searches based on evidence gaps.
-   Deduplication and source clustering.
-   Agent-specific retrieval policies.
-   Optional reranking model.

## Phase 6 --- Production scaling

-   PostgreSQL in place of SQLite.
-   Redis or dedicated cache if needed.
-   Background fetch/extraction jobs.
-   Worker queues.
-   Observability and structured metrics.
-   Authentication, quotas and rate limiting.
-   Multi-tenant isolation.
-   Deployment and horizontal scaling.

------------------------------------------------------------------------

# 24. Architecture Decisions and Rationale

  -----------------------------------------------------------------------
  Decision                MVP choice              Rationale
  ----------------------- ----------------------- -----------------------
  Deployment shape        Modular monolith        Fast to build and
                                                  integrate; boundaries
                                                  remain clear

  API                     Three POST endpoints    Matches benchmark
                                                  contract

  Search                  Tavily + supplied       Covers default and
                          search URL adapter      benchmark-provided
                                                  search

  Fetching                HTTPX                   Lightweight
                                                  asynchronous HTTP

  Parsing                 BeautifulSoup/lxml      DOM and table
                                                  inspection

  Article extraction      Trafilatura fallback    Better main-text
                                                  extraction

  Slice ranking           BM25                    Low dependency and fast
                                                  implementation

  Embeddings              Deferred                Avoid model setup and
                                                  latency until baseline
                                                  is measured

  Fusion                  Deferred; RRF planned   Simple future hybrid
                                                  approach

  Persistence             SQLite                  Enough for a
                                                  single-process MVP

  Cache                   SQLite-backed           Avoid repeated network
                                                  and extraction work

  Frontend                Optional                API correctness has
                                                  higher priority

  LLM                     Not required            Deterministic and
                                                  easier to debug
  -----------------------------------------------------------------------

------------------------------------------------------------------------

# 25. Risks and Mitigations

  -----------------------------------------------------------------------
  Risk                    Impact                  Mitigation
  ----------------------- ----------------------- -----------------------
  Search provider returns High                    Support supplied search
  poor results                                    URL, normalize
                                                  providers, test
                                                  role/freshness

  Search API key missing  High                    Mock provider for
  or quota exhausted                              integration; clear
                                                  startup/config errors

  Page blocks HTTP fetch  High                    Structured `blocked`
                                                  error and warning where
                                                  appropriate

  JavaScript-rendered     Medium                  Partial warning;
  page                                            browser rendering is
                                                  future scope

  Table flattened         High                    Dedicated table
  incorrectly                                     serializer and table
                                                  fixtures

  Slice ID mismatch       Critical                Persist IDs and test
                                                  inspect-to-open flow

  Stale cache             Medium                  TTL, content hash and
                                                  `outdated` warning

  Prompt injection in     High                    Treat page as untrusted
  page                                            data; detect and warn;
                                                  never execute

  SSRF through submitted  Critical                Scheme, DNS/IP,
  URL                                             redirect and
                                                  response-size
                                                  validation

  Hybrid search consumes  High                    BM25-only MVP;
  time                                            embeddings behind
                                                  interface

  Integration conflicts   Critical                Shared schemas, fixed
                                                  function signatures,
                                                  early merges

  Oversized response      High                    Enforce byte limits and
                                                  truncate at safe slice
                                                  boundaries
  -----------------------------------------------------------------------

------------------------------------------------------------------------

# 26. Final Technical Direction

Build the MVP as a **single FastAPI modular monolith** with:

-   Contract-compatible `/find`, `/inspect`, and `/open`.
-   Tavily and supplied-search-URL provider adapters.
-   HTTPX fetching.
-   BeautifulSoup/lxml parsing.
-   Trafilatura fallback.
-   Section and table slice generation.
-   BM25-only ranking.
-   SQLite persistence and caching.
-   Stable slice IDs and exact retrieval.
-   Structured warnings and errors.
-   Security controls for untrusted URLs and page content.

Keep ranking, search providers, extraction, repositories, and storage
behind interfaces. This provides the extension points for hybrid
retrieval, embeddings, PDFs, richer provenance, and multi-hop agent
workflows without making any of those features prerequisites for the
MVP.

**The MVP objective is reliable evidence retrieval at slice level---not
maximum algorithmic complexity.**
