# Manual & Live Test Cases (`agent-search/1`)

Interactive UI: **`http://127.0.0.1:8787/ui`**  
API Base URL: **`http://127.0.0.1:8787`**  
Full automated suite: **`.venv/bin/python -m pytest -v`**

## Setup

```bash
# Ensure .env has TAVILY_API_KEY set
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8787 --reload
```

---

## Test Case 1 — End-to-End `/find → /inspect → /open` (Verified First Article Result)

Covers **Blocker #1** (token reduction ≥70%), **Blocker #2** (exact source text), and **Blocker #7** (structured table preservation).

### Input
1. **`POST /find`**
   ```json
   {
     "contract": "agent-search/1",
     "query": "Cloudflare Workers pricing",
     "role": "finance",
     "freshness": { "max_age_days": 365 }
   }
   ```
2. **`POST /inspect`** (click **Inspect →** on result #1)
   ```json
   {
     "contract": "agent-search/1",
     "url": "https://developers.cloudflare.com/workers/platform/pricing#sp34003e55",
     "query": "paid plan requests included"
   }
   ```
3. **`POST /open`** (click the top slice `s_9fdc174ee4dd4b65`)
   ```json
   {
     "contract": "agent-search/1",
     "url": "https://developers.cloudflare.com/workers/platform/pricing#sp34003e55",
     "slice_id": "s_9fdc174ee4dd4b65"
   }
   ```

### Verified Actual Result for the First Article (`Pricing · Cloudflare Workers docs`)

- **`POST /find`** — `200 OK` · `2,668 B` (limit: 64 KiB)
  ```json
  {
    "url": "https://developers.cloudflare.com/workers/platform/pricing#sp34003e55",
    "title": "Pricing · Cloudflare Workers docs",
    "date": null,
    "trust": 0.85,
    "why": "Matches cloudflare, pricing, workers; product pricing URL; role terms pricing; publisher domain; date unknown"
  }
  ```
- **`POST /inspect`** — `200 OK` · `4,092 B` (limit: 64 KiB) · **`48` slices** · **`5,465` total estimated tokens** · **`warnings: []`**
  Top 3 returned slices:
  ```json
  [
    {
      "slice_id": "s_9fdc174ee4dd4b65",
      "kind": "table",
      "title": "Table 14",
      "tokens": 86
    },
    {
      "slice_id": "s_7b0c76553e23e8d3",
      "kind": "section",
      "title": "Pricing",
      "tokens": 126
    },
    {
      "slice_id": "s_e9ceec0beb458dcf",
      "kind": "table",
      "title": "Table 8",
      "tokens": 114
    }
  ]
  ```
- **`POST /open`** — `200 OK` · `408 B` (limit: 256 KiB)
  ```json
  {
    "slice_id": "s_9fdc174ee4dd4b65",
    "kind": "table",
    "content": "| Workers Free plan | Workers Paid plan\n--- | --- | ---\nRows reads 1,2 | 5 million / day | First 25 billion / month included + $0.001 / million rows\nRows written 1,2,3,4 | 100,000 / day | First 50 million / month included + $1.00 / million rows\nSQL Stored data 5 | 5 GB (total) | 5 GB-month, + $0.20/ GB-month",
    "date": "2026-12-21",
    "warnings": []
  }
  ```
- **Token reduction:** `5,465 → 86` tokens (**98.4% fewer tokens**, exceeding the 70% target).

> **Observed quality notes (good items for demo polish):**
> - **Member 2 (`/inspect`):** The table slice is titled `"Table 14"` (generic) instead of its nearby heading/caption (e.g. D1/Durable Objects SQLite pricing), and the header row is missing the leading blank column (`| Workers Free plan | Workers Paid plan` over 3 columns).
> - **Member 2 (`/inspect` ranking):** For query `"paid plan requests included"`, the main Workers `Pricing` section (`s_7b0c76553e23e8d3`) ranked #2 behind the SQLite storage table (`s_9fdc174ee4dd4b65`).
> - **Member 1 (`/find`):** The returned URL contains a `#sp34003e55` fragment and `date: null` even though `/inspect` successfully recovered `2026-12-21` from the page.

---

## Test Case 2 — Role-Aware Search (Blocker #9)

Run the **same query** 3 times in `/ui`, changing only **Role**:

| Run | Query | Role | Max Age | Expected Result |
|---|---|---|---|---|
| 2A | `Cloudflare Workers` | `finance` | *(blank)* | Top results focus on pricing, billing, plans, and quotas |
| 2B | `Cloudflare Workers` | `security` | *(blank)* | Top results focus on isolation, security, encryption, compliance, or CVEs |
| 2C | `Cloudflare Workers` | `engineering` | *(blank)* | Top results focus on technical docs, limits, runtime, or API reference |

**Pass criteria:** The 3 top-3 URL lists are meaningfully different and tailored to each role.

---

## Test Case 3 — Freshness / "Old Pages Win" (Blocker #5)

| Run | Query | Role | Max Age (days) | Expected Result |
|---|---|---|---|---|
| 3A | `Tailwind CSS installation` | `engineering` | `365` | Official Tailwind v4 docs (`@tailwindcss/vite` / `@import "tailwindcss"`) outrank old Tailwind v3 `npx tailwindcss init` tutorials |
| 3B | `Python 3.13 release notes` | `engineering` | `365` | Official `python.org` release notes rank at the top with `YYYY-MM-DD` date (not fabricated) |

**Pass criteria:** Newest official source ranks first; `date` is valid `YYYY-MM-DD` or `null` (never today's fetch date).

---

## Test Case 4 — Tables & Exact Numbers (Blocker #7 & #1)

| Run | Query | Role | Slice to Inspect/Open | Pass Criteria |
|---|---|---|---|---|
| 4A | `GitHub pricing plans` | `finance` | Any `table` slice | Plan names (Free / Team / Enterprise), rows, and numbers remain aligned in columns |
| 4B | `Supabase pricing database size free tier` | `finance` | Pricing/limits `table` or `section` | Returns exact storage/tier limit in far fewer tokens than total page |
| 4C | `OpenAI API rate limits` | `engineering` | Rate limits `table` or `section` | Returns exact RPM/TPM numbers without dumping the full reference page |

---

## Test Case 5 — Original Sources vs Spam / Affiliate Lists (Blocker #6)

| Run | Query | Role | Expected Result |
|---|---|---|---|
| 5A | `Stripe API webhooks signature verification` | `security` | `docs.stripe.com` ranks #1 with higher `trust` than SEO/blog posts |
| 5B | `Redis vs Celery vs BullMQ background jobs` | `engineering` | Original documentation / benchmark articles beat generic "Top 10" affiliate lists |

---

## Test Case 6 — Direct `/inspect → /open` (No Tavily Key Needed)

Paste directly into Column 2 (`/inspect`):

| Run | URL | Slice Query | Expected Result |
|---|---|---|---|
| 6A | `https://developers.cloudflare.com/workers/platform/limits/` | `CPU time limit paid plan` | Returns slices + `warnings: []`; opening top slice returns exact limits text |
| 6B | `https://tailwindcss.com/docs/installation/using-vite` | `install tailwind vite` | Returns v4 install instructions (not `npx tailwindcss init`) |
| 6C | `https://www.marvel.com/articles/movies/avengers-doomsday-everything-to-know` | `avengers doomsday movie` | Fetches cleanly over NAT64 (`200 OK`, no `500` error) |

---

## Test Case 7 — Canonical / Redirect URL Matching (`/inspect → /open`)

1. Call `/inspect` with a URL containing a tracking param or fragment (e.g. `https://developers.cloudflare.com/workers/platform/pricing?refer=tracker`).
2. Call `/open` with that **same original URL** and a returned `slice_id`.
3. **Pass criteria:** `200 OK` returning the exact `slice_id` and content (even though SQLite stores `<link rel="canonical">` without `?refer=tracker`).

---

## Test Case 8 — Security: SSRF & Non-HTTP Blocking

Run in Column 2 (`/inspect`) or via `curl`:

```bash
# 8A: Localhost SSRF -> must return 403 {"error": {"code": "blocked", ...}}
curl -i -X POST http://127.0.0.1:8787/inspect \
  -H "Content-Type: application/json" \
  -d '{"contract": "agent-search/1", "url": "http://127.0.0.1:8787/docs", "query": "test"}'

# 8B: Non-HTTP scheme -> must return 422 {"error": {"code": "unsupported", ...}}
curl -i -X POST http://127.0.0.1:8787/inspect \
  -H "Content-Type: application/json" \
  -d '{"contract": "agent-search/1", "url": "file:///etc/passwd", "query": "secret"}'
```

---

## Test Case 9 — Contract & Error Handling Checks

```bash
# 9A: Missing slice -> 404 {"error": {"code": "not_found", ...}}
curl -i -X POST http://127.0.0.1:8787/open \
  -H "Content-Type: application/json" \
  -d '{"contract": "agent-search/1", "url": "https://example.com", "slice_id": "does_not_exist"}'

# 9B: Wrong contract version -> 400 {"error": {"code": "unsupported", ...}}
curl -i -X POST http://127.0.0.1:8787/open \
  -H "Content-Type: application/json" \
  -d '{"contract": "wrong/0", "url": "https://example.com", "slice_id": "s_1"}'

# 9C: Valid slice_id queried under an unrelated URL -> 404 not_found (no cross-URL leak)
curl -i -X POST http://127.0.0.1:8787/open \
  -H "Content-Type: application/json" \
  -d '{"contract": "agent-search/1", "url": "https://other.example/pricing", "slice_id": "s_9fdc174ee4dd4b65"}'
```

---

## Quick Scoreboard

| Case | Endpoint(s) | Status | Notes |
|---|---|---|---|
| 1 | `/find → /inspect → /open` | **PASS** | 98.4% token reduction (`5,465 → 86`); see header/title note above |
| 2 | `/find` (3 roles) | [ ] | |
| 3 | `/find` (freshness) | [ ] | |
| 4 | `/find → /inspect → /open` (tables) | [ ] | |
| 5 | `/find` (original vs spam) | [ ] | |
| 6 | `/inspect → /open` (direct URLs) | [ ] | |
| 7 | `/inspect → /open` (canonical mismatch) | [ ] | |
| 8 | `/inspect` (SSRF + `file://`) | [ ] | |
| 9 | `/open` (404 / 400 / isolation) | [ ] | |
