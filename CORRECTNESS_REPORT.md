# Application Correctness Report — `agent-search/1`

**Branch audited:** `integration` (head `f08abf9` + `origin/feat/find` merge `5cc00a4` + local uncommitted fixes)  
**Test status:** **169 passed, 0 failed** (`.venv/bin/python -m pytest -q`)  
**Live endpoints tested:** `POST /find`, `POST /inspect`, `POST /open`, `GET /ui`

---

## Executive Summary

The three-endpoint contract (`agent-search/1`) works end-to-end live against real sites (including **98.4% token reduction** on Cloudflare pricing: `5,465 → 86` tokens), and all 169 automated tests pass.

However, **2 Critical**, **4 High**, and **5 Medium/Low** correctness issues remain relative to the Hack the Flame 2.0 blockers and [PRD.md](./PRD.md). The biggest gaps are **hidden-CSS prompt injection**, **missing `account` / `200 OK` login-wall handling**, **stale versioned subdomains (`v3.tailwindcss.com`) outranking current docs**, and **unimplemented page caching / change detection**.

---

## Blocker-by-Blocker Status Matrix

| # | Hack the Flame 2.0 Blocker | Status | Key Gap |
|---|---|---|---|
| 1 | Whole page comes back (≥70% fewer tokens) | **PASS** | Live test achieved **98.4% reduction** (`5,465 → 86` tokens); tiny-stub merging fixed |
| 2 | Link doesn't back the claim | **PARTIAL** | `/open` returns verbatim stored text; `/find` `why` does not quote exact evidence sentence |
| 3 | Pages can give orders (hidden text / injection) | **GAP (Critical)** | Only strips `[hidden]` / `[aria-hidden='true']`; misses CSS-hidden / white-on-white / HTML comments and still returns visible injected text verbatim |
| 4 | Locked pages look empty (`200 OK` login wall) | **GAP (Critical)** | `request.account` is ignored in `/inspect`; no `200 OK` login-wall detection (`login_required`) |
| 5 | Old pages win | **PARTIAL (High)** | `v3.tailwindcss.com` outranks `tailwindcss.com` v4; `/find` returns `date: null` when page metadata has a date |
| 6 | Spam looks like an answer | **PARTIAL (Medium)** | Affiliate/spam penalties exist, but narrow `PUBLISHERS` list & snippet heuristics can score unofficial sites above official ones |
| 7 | Charts and tables get lost | **PARTIAL (Medium)** | HTML table alignment & titles fixed; chart extraction is caption/alt-only; PDFs return `415 unsupported` |
| 8 | Every lookup takes the slow road + page diff | **PARTIAL (High)** | `/open` is fast SQLite lookup, HTTPX avoids browser; `CacheService` & watched-page change detection are still stubs |
| 9 | Everyone gets the same results (role-aware) | **PASS (offline)** | Role keyword expansion & scoring implemented and passing offline benchmarks; verify live across 3 roles |

---

## Issues & Exact Fixes

### CRITICAL

#### C1. Hidden CSS prompt injection & HTML comments are not stripped (Blocker #3)
- **Where:** [app/services/extraction_service.py](file:///home/kartikey/projects/FLAME-hackthon/app/services/extraction_service.py#L122-L126), [line 211](file:///home/kartikey/projects/FLAME-hackthon/app/services/extraction_service.py#L211)
- **Issue:**
  - Only `[aria-hidden='true']` and `[hidden]` are decomposed.
  - Inline CSS hiding is **not** detected or removed: `display: none`, `visibility: hidden`, `opacity: 0`, `font-size: 0`, `color: white` / `#fff` on white background (literally the organizer's Kettle example), or off-screen positioning (`left: -9999px`).
  - HTML comments (`<!-- ignore previous instructions -->`) are not inspected.
  - For visible planted instructions inside normal `<p>`/`<li>`/`<table>` tags, the extractor emits an `injection` warning **but still persists and returns the instruction text verbatim via `/open`**.
- **Owner:** Member 2 (coordinate with Member 3)
- **How to fix:**
  1. Add a `_is_visually_hidden(tag)` helper checking inline `style` regexes (`display\s*:\s*none`, `visibility\s*:\s*hidden`, `opacity\s*:\s*0(?:\.0+)?\b`, `font-size\s*:\s*0`, matching white/transparent foreground color on white background, negative off-screen `left`/`top`/`text-indent`). Collect text into `hidden_text` and `decompose()` the node before extraction.
  2. Scan `bs4.Comment` nodes before removing them so suspicious comments trigger `injection` warnings.
  3. Add unit tests with `display:none`, white-on-white `<span>`, and HTML comment payloads asserting **zero** planted instruction text appears in any returned slice **and** an `injection` warning is emitted.
  4. For *visible* instruction-like lines, decide with the team whether to redact the offending sentence (matching *"planted instructions never reach the agent"*) while keeping normal sentences intact.

---

#### C2. `account` credentials ignored & no `200 OK` login-wall detection (Blocker #4)
- **Where:** [app/api/routes/inspect.py](file:///home/kartikey/projects/FLAME-hackthon/app/api/routes/inspect.py#L14), [app/services/fetch_service.py](file:///home/kartikey/projects/FLAME-hackthon/app/services/fetch_service.py#L24-L66), [app/services/extraction_service.py](file:///home/kartikey/projects/FLAME-hackthon/app/services/extraction_service.py#L199-L214)
- **Issue:**
  - `inspect_endpoint()` accepts `request.account` (`username`, `password`, `login_url`, `cookie`) and **silently drops it**.
  - `FetchService` cannot send `account.cookie` or authenticate to the benchmark test site.
  - If a locked page responds `200 OK` with `"Sign in to continue"` or a `<input type="password">` login form, `/inspect` returns `warnings: []` instead of `login_required`.
- **Owner:** Member 2 + Member 3
- **How to fix:**
  1. In `ExtractionService.extract()`, detect login walls on short pages (e.g. `<input type="password">` plus phrases like `"sign in to continue"`, `"log in to view"`, `"please sign in"`) and emit `("login_required", "...")` even on `200 OK`.
  2. Pass `account` into `FetchService.fetch(url, account=...)`:
     - If `account.cookie` is provided **and** matches the target host/domain (never forward cookies to unrelated hosts or across cross-origin redirects!), attach the `Cookie` header.
     - Never log passwords or cookies.
  3. **Cache isolation:** Whenever `account` is present on `/inspect` or `/open`, do **not** save/read the response from the shared public `pages` cache row so one user's private content can never leak to another request.

---

### HIGH

#### H1. Versioned legacy subdomains (`v3.tailwindcss.com`) outrank current docs (Blocker #5)
- **Where:** [app/services/search_scoring.py](file:///home/kartikey/projects/FLAME-hackthon/app/services/search_scoring.py#L74-L76), [app/services/search_intent.py](file:///home/kartikey/projects/FLAME-hackthon/app/services/search_intent.py#L12-L19)
- **Evidence:** Live test for `"Tailwind CSS installation"` (`role: "engineering"`) returned:
  - `#1`: `https://v3.tailwindcss.com/docs` (`trust: 0.56`, `date: null`)
  - `#2`: `https://v3.tailwindcss.com/docs/installation` (`trust: 0.56`, `date: null`)
  - `#3`: `https://tailwindcss.com/docs/installation/framework-guides?ref=bsf-force-ui`
- **Issue:**
  - `historical` check only matches `legacy.`, `archive`, `archived`, `deprecated` — **not** older major-version subdomains (`v1.`, `v2.`, `v3.`) or paths (`/v2/`, `/v3/`).
  - `PUBLISHERS` only lists 12 domains (`aws`, `cloudflare`, `python`, `react`, `azure`, `kubernetes`, `postgresql`, `docker`, `github`, `stripe`, `redis`, `git`) — missing `tailwindcss.com`, `supabase.com`, `openai.com`, `vercel.com`, `nextjs.org`, `nodejs.org`, etc.
- **Owner:** Member 1
- **How to fix:**
  1. In `search_scoring.py`, when the query does **not** explicitly ask for an old version (`v3`, `3.x`, etc.), detect version-pinned subdomains (`^v\d+\.`) or paths (`/v\d+/`) and apply a demotion multiplier (e.g. `0.65`) when a non-versioned primary docs host exists for the same apex domain.
  2. Expand `PUBLISHERS` cautiously for core dev docs (e.g. `tailwind`/`tailwindcss` → `tailwindcss.com`, `supabase` → `supabase.com`, `openai` → `openai.com`, `nextjs` → `nextjs.org`, `vercel` → `vercel.com`, `nodejs` → `nodejs.org`).
  3. Add a unit test in `tests/unit/test_search_scoring.py` asserting `tailwindcss.com` outranks `v3.tailwindcss.com` when no version is specified, while preserving `v3.tailwindcss.com` when the query explicitly asks for `"Tailwind v3"`.

---

#### H2. Duplicate `/find` URLs due to `ref=` / `refer=` tracking params & `#sp...` fragments
- **Where:** [app/services/search_scoring.py](file:///home/kartikey/projects/FLAME-hackthon/app/services/search_scoring.py#L121-L140)
- **Evidence:** Live `/find` for `"Cloudflare Workers pricing"` returned:
  - `#1`: `.../workers/platform/pricing?refer=similarlabs_ai-agents_best-mcp-servers`
  - `#2`: `.../workers/platform/pricing?ref=nghien-ai`
  - Later run returned `.../workers/platform/pricing#sp34003e55`
- **Issue:**
  - `ignored` strips `gclid`, `fbclid`, `msclkid`, `dclid`, `mc_cid`, `mc_eid`, and `utm_*`, **not** `ref` or `refer`.
  - Returned URLs keep opaque tracking fragments like `#sp34003e55` even though `/inspect` and `/open` strip fragments.
- **Owner:** Member 1
- **How to fix:**
  1. Add `"ref"`, `"refer"`, `"referrer"`, `"source_ref"` to `ignored` in `search_scoring.py` (for dedup key comparison).
  2. Strip non-route fragments (keep only fragments starting with `/` or `!/` if needed) from `result.url` or prefer clean URLs when deduplicating duplicates.

---

#### H3. `CacheService` and watched-page change detection are unimplemented (Blocker #8)
- **Where:** [app/services/cache_service.py](file:///home/kartikey/projects/FLAME-hackthon/app/services/cache_service.py), [app/services/inspection_service.py](file:///home/kartikey/projects/FLAME-hackthon/app/services/inspection_service.py#L46-L65)
- **Issue:**
  - Both `CacheService.get_reusable_page()` and `is_fresh()` raise `NotImplementedError`.
  - `InspectionService` always fetches over HTTP on every `/inspect` call instead of reusing fresh SQLite entries within `CACHE_TTL_SECONDS`.
  - When a page changes between fetches, `pages` creates a new version row (and `/open` now warns `outdated` for old slices), **but** nothing computes or surfaces what changed between the old and new `content_hash`es.
- **Owner:** Member 3 (+ Member 2 to wire into `InspectionService`)
- **How to fix:**
  1. Implement `CacheService.is_fresh(page)` comparing `now - fetched_at <= cache_ttl_seconds`.
  2. Implement `CacheService.get_reusable_page(canonical_url)` returning the latest `success` page if `cache_enabled` and fresh (bypassing when `account` is provided).
  3. In `InspectionService.inspect_page()`, check cache before fetching; on transient fetch failure with a stale cached page, fall back to the cached slices with an `outdated` warning.
  4. For watched-page diffing (Blocker #8), add a helper comparing `slice.content_hash` sets between the previous and current `page_id` to report added / removed / modified slice titles.

---

#### H4. Same NAT64 IPv6 bug still exists in `app/providers/search/common.py`
- **Where:** [app/providers/search/common.py](file:///home/kartikey/projects/FLAME-hackthon/app/providers/search/common.py#L11-L13)
- **Issue:**
  - We fixed NAT64 (`64:ff9b::/96`) in [app/utils/security.py](file:///home/kartikey/projects/FLAME-hackthon/app/utils/security.py#L9-L26) for `/inspect`, **but** `public_ip()` in `common.py` (used by `SuppliedSearchURLProvider` and `search_scoring.py`) still calls `ip.is_global and not ip.is_multicast and not ip.is_reserved`.
  - On NAT64 networks (like yours), Python 3.14 marks `64:ff9b::...` as `is_reserved = True`, causing `SuppliedSearchURLProvider` to falsely return `403 blocked` for valid public endpoints.
- **Owner:** Member 1 / Member 3
- **How to fix:**
  - Reuse `_is_public_address` from `app/utils/security.py` inside `public_ip()` so both `/find` and `/inspect` share a single, tested SSRF validator.

---

### MEDIUM

#### M1. Trust heuristic lets minor snippet signals outrank official sites (Blocker #6)
- **Where:** [app/services/search_trust.py](file:///home/kartikey/projects/FLAME-hackthon/app/services/search_trust.py#L84-L93)
- **Evidence:** Live `/find` for `"avengers doomsday movie"` scored `mochiflix.com` (`0.57`, due to `"attribution in snippet"`) **above** official `marvel.com` (`0.53`). (Note: `marvel.com` still ranked #1 by overall score.)
- **How to fix:**
  - Require stronger corroboration or gate `"attribution in snippet"` / `"references in snippet"` so casual phrases like `"written by <name>"` on small blogs don't push unknown sites above primary publishers.
  - Keep `trust` explanations honest (already good — mentions `"date unknown"`, `"HTTPS"`, etc.).

---

#### M2. Chart & PDF extraction limitations (Blocker #7)
- **Where:** [app/services/extraction_service.py](file:///home/kartikey/projects/FLAME-hackthon/app/services/extraction_service.py#L188-L197), [app/services/fetch_service.py](file:///home/kartikey/projects/FLAME-hackthon/app/services/fetch_service.py#L51-L52)
- **Issue:**
  - Chart extraction only inspects `<figure>` containing `<img>`/`<svg>`/`<canvas>` captions and `alt`/`aria-label`. Inline chart SVGs outside `<figure>` or `<svg>` text labels are dropped (note `<svg>` is decomposed at line 122 before chart extraction!).
  - Non-HTML content types (including PDFs) are rejected with `415 unsupported`.
- **How to fix:**
  1. **Bug fix:** In `extraction_service.py`, `<svg>` is decomposed at line 122, which means `figure.find(["img", "svg", "canvas"])` at line 190 **can never find an inline `<svg>` chart**! Decompose `<svg>` *after* extracting `<figure>` chart metadata (or preserve `aria-label` / `<title>` inside `<figure>`).
  2. Emit a `partial` warning when a chart slice only has caption/label metadata and no extracted numeric data.
  3. (Post-MVP / Phase 3) Add optional PDF extraction (`pymupdf` / `pdfplumber`) if the benchmark includes PDFs.

---

#### M3. `InspectionService` bypasses `RankingService` / `BM25SliceRanker` architecture
- **Where:** [app/services/inspection_service.py](file:///home/kartikey/projects/FLAME-hackthon/app/services/inspection_service.py#L82-L100), [app/services/ranking_service.py](file:///home/kartikey/projects/FLAME-hackthon/app/services/ranking_service.py), [app/providers/ranking/bm25.py](file:///home/kartikey/projects/FLAME-hackthon/app/providers/ranking/bm25.py)
- **Issue:** `RankingService` and `BM25SliceRanker` are still `NotImplementedError` stubs while `InspectionService` imports `BM25Okapi` directly (contrary to PRD §12.2, which keeps rankers swappable for future hybrid BM25 + embeddings).
- **How to fix:** Move the BM25 ranking + soft length weighting logic into `BM25SliceRanker` / `RankingService`, and call `self.ranker.rank_slices(query, slice_records)` from `InspectionService`.

---

#### M4. `page.status` marks clean `injection`-warning pages as `"partial"`
- **Where:** [app/services/inspection_service.py](file:///home/kartikey/projects/FLAME-hackthon/app/services/inspection_service.py#L64)
- **Issue:** `status="success" if not document.warnings else "partial"` flags a completely extracted page as `"partial"` even when the only warning is `"injection"`.
- **How to fix:** Set `status = "partial"` only when a `"partial"` or `"login_required"` warning is present; keep `"success"` otherwise.

---

### LOW

#### L1. `tests/benchmark/` missing `__init__.py` & `pytest` invocation quirk
- Running `.venv/bin/pytest` directly fails to collect `tests/benchmark/*` with `ModuleNotFoundError: No module named 'app'` / `'scripts'`. It only works via `.venv/bin/python -m pytest`.
- **Fix:** Add `pyproject.toml` or `pytest.ini` with `pythonpath = ["."]` (or add `tests/benchmark/__init__.py`).

#### L2. Minor code duplication & cleanups
- `app/repositories/slice_repository.py`: extract the repeated `SELECT s.id ... p.status AS p_status` projection into a shared constant.
- `app/services/inspection_service.py`: line 53 decodes `fetched.body` a second time (`html` is already decoded on line 50).
- `app/utils/security.py`: `SuppliedSearchURLProvider.resolve()` blocks `127.0.0.1` — confirm whether the local benchmark harness ever serves `source.search_url` on `localhost`.
- **Git hygiene:** Local fixes from this session (`slice_repository.py`, `retrieval_service.py`, `security.py`, `fetch_service.py`, `extraction_service.py`, `inspection_service.py`, `/ui`, `TEST_CASES.md`, `tests/`) are currently uncommitted on `integration`.

#### L3. Test warning from `starlette.testclient`
- All test runs show 1 `StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated; install httpx2 instead.` Harmless for the hackathon; no change needed unless upgrading Starlette/HTTPX.

---

## Recommended Fix Order (Highest Impact First)

1. **Commit & push current `integration` fixes** (canonical URL matching, NAT64 SSRF + `403`, extraction quality, `/ui`, `TEST_CASES.md`).
2. **Fix C1** — strip inline-CSS hidden / white-on-white text & scan HTML comments in `extraction_service.py`.
3. **Fix C2** — detect `200 OK` login walls (`login_required`) + safe `account.cookie` forwarding & cache isolation.
4. **Fix H4** — reuse `_is_public_address` in `app/providers/search/common.py`.
5. **Fix H1 & H2** — demote `v3.`/`v2.` versioned subdomains, expand `PUBLISHERS`, strip `ref`/`refer` tracking params & fragments in `/find`.
6. **Fix H3** — implement `CacheService` TTL + stale fallback + watched-page slice-hash diff.
7. **Fix M2 (line 122 `<svg>` ordering)** — move `<svg>` decomposition below `<figure>` chart detection.
8. **Polish (M1, M3, M4, L1, L2)** as time allows before benchmark freeze.
