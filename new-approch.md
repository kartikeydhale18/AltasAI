Here is the complete, detailed engineering specification you can paste into **Antigravity** (or follow file-by-file) to implement the lightweight hybrid pipeline and fix the benchmark failures.

---

## 1. Dependencies & Architecture

Keep the environment strictly CPU-only and lightweight—**do not** install `torch`, `sentence-transformers`, or `faiss`.

```bash
pip install fastembed numpy rank-bm25 httpx beautifulsoup4 lxml trafilatura

```

* **Embedding Model:** `fastembed.TextEmbedding(model_name="BAAI/bge-small-en-v1.5")` — a quantized ONNX model (384 dimensions, 512-token max context) that runs fast on CPU with minimal RAM.
* **Module layout:**
* `app/db.py` — SQLite schema, URL normalization, snippet/slice/embedding caching.
* `app/embedder.py` — Singleton `FastEmbed` loader + async thread wrapper.
* `app/slicer.py` — HTML fetching (1.5 MB cap), safety warnings, heading-grouped slicing, Markdown table conversion.
* `app/ranker.py` — BM25 + FastEmbed cosine similarity + Reciprocal Rank Fusion (RRF).
* `app/main.py` — FastAPI `lifespan` + `/find`, `/inspect`, `/open`.



---

## 2. SQLite Schema & URL Normalization (`app/db.py`)

Your previous benchmark logs showed `404 Not Found` on `/open` and empty results on `403/502` pages. Fix both at the database layer:

1. **URL Normalization:** Before reading or writing any URL, strip fragments (`#...`), trailing slashes, and lowercase the scheme/host (e.g., `[https://Example.com/page/#top](https://Example.com/page/#top)` -> `[https://example.com/page](https://example.com/page)`).
2. **Three SQLite Tables:**

```sql
-- 1. Stores Tavily snippets from /find as a fallback if /inspect hits 403/502/404
CREATE TABLE IF NOT EXISTS search_snippets (
    url TEXT PRIMARY KEY,
    title TEXT,
    snippet TEXT,
    published_date TEXT,
    updated_at REAL
);

-- 2. Maps requested URL -> final redirected URL so /open never 404s on redirects
CREATE TABLE IF NOT EXISTS url_aliases (
    requested_url TEXT PRIMARY KEY,
    canonical_url TEXT NOT NULL
);

-- 3. Stores parsed slices + raw float32 embedding bytes (384 * 4 = 1536 bytes/slice)
CREATE TABLE IF NOT EXISTS page_slices (
    canonical_url TEXT NOT NULL,
    slice_id TEXT NOT NULL,
    slice_type TEXT NOT NULL,      -- 'section' | 'table' | 'fallback'
    heading TEXT,
    preview TEXT,                  -- 1-sentence summary for /inspect
    content TEXT NOT NULL,
    token_estimate INTEGER,
    embedding BLOB,                -- numpy float32 .tobytes()
    PRIMARY KEY (canonical_url, slice_id)
);

```

---

## 3. Non-Blocking FastEmbed Singleton (`app/embedder.py`)

Load the ONNX model **once** at FastAPI startup via `lifespan` (never inside a route), and run CPU inference inside `asyncio.to_thread` so concurrent benchmark tasks don't stall the event loop:

```python
import asyncio
import numpy as np
from fastembed import TextEmbedding

_model: TextEmbedding | None = None

def init_embedder() -> None:
    global _model
    if _model is None:
        # Quantized ONNX model, 384-dim, L2-normalized outputs
        _model = TextEmbedding(model_name="BAAI/bge-small-en-v1.5", threads=4)

def _embed_sync(texts: list[str]) -> np.ndarray:
    assert _model is not None, "Embedder not initialized"
    # embed() returns a generator of float32 numpy arrays
    vecs = list(_model.embed(texts))
    return np.asarray(vecs, dtype=np.float32)

async def embed_texts(texts: list[str]) -> np.ndarray:
    if not texts:
        return np.empty((0, 384), dtype=np.float32)
    return await asyncio.to_thread(_embed_sync, texts)

```

*Note:* `BAAI/bge-small-en-v1.5` outputs normalized vectors, so `doc_vecs @ q_vec` directly computes cosine similarity without extra normalization.

---

## 4. Fetching, Slicing & Table Preservation (`app/slicer.py`)

### A. Safe Fetching (Fixes `413`, `403`, `404`, `502`)

* Use realistic Chrome headers (`User-Agent`, `Accept`, `Accept-Language`) and a strict `8s` timeout.
* **Fix `413 Content Too Large`:** Stream the response and stop reading after **1.5 MB** (`1_500_000` bytes). Never raise `413`; parse the truncated HTML instead.
* **Graceful Error Handling:** If the upstream site returns `401`, `403`, `404`, `429`, `5xx`, or raises a timeout/DNS error, **do not** raise an `HTTPException`. Return a structured fetch failure so `/inspect` can return `200 OK` with a warning + the cached Tavily fallback slice.

### B. Heading-Grouped Slicing (Fixes Fragmented Context)

Instead of splitting every `<p>` tag into its own slice (which separates headings from their numbers/tables):

1. Run **warning checks** on raw HTML first:
* Hidden text / prompt injection (`display:none`, `opacity:0`, `"ignore previous instructions"`).
* Empty JS shell (HTML > 10 KB but visible text < 200 chars).


2. Strip `<script>`, `<style>`, `<nav>`, `<footer>`, `<aside>`, `<noscript>`.
3. Walk the main content (`<main>`, `<article>`, or `<body>`) in document order:
* Start a new `section` slice whenever you hit `h1`, `h2`, or `h3`.
* Append subsequent `<p>`, `<ul>`, `<ol>`, and `<pre>` text to the current section (up to ~800 tokens; if longer, split into `sec_1a`, `sec_1b` while keeping the same heading).
* Whenever you hit a `<table>`, emit it as its own `table` slice (`tbl_1`, `tbl_2`, ...) formatted cleanly as a **Markdown table** (`| col1 | col2 |`), and attach the nearest preceding heading so the ranker knows what the table is about.


4. For every slice, generate a short `preview` (first ~160 characters of clean text) so the agent can see what's inside during `/inspect`.

---

## 5. Hybrid Ranking: BM25 + FastEmbed RRF (`app/ranker.py`)

Rank all slices on a page by combining exact keyword matching (BM25) with semantic meaning (FastEmbed) via **Reciprocal Rank Fusion (`k = 60`)**:

```python
import re
import numpy as np
from rank_bm25 import BM25Okapi

def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())

def rrf_hybrid_rank(
    query: str,
    slices: list[dict],
    q_vec: np.ndarray,
    doc_vecs: np.ndarray,
    k: int = 60,
) -> list[dict]:
    if not slices:
        return []

    # 1. BM25 keyword scores
    corpus = [_tokenize(f"{s['heading']} {s['content']}") for s in slices]
    bm25 = BM25Okapi(corpus)
    bm25_scores = bm25.get_scores(_tokenize(query))

    # 2. Semantic cosine similarity (dot product of normalized vectors)
    sem_scores = (doc_vecs @ q_vec).tolist()

    # 3. Convert both score lists to 1-based ranks (1 = best)
    n = len(slices)
    bm25_order = sorted(range(n), key=lambda i: bm25_scores[i], reverse=True)
    sem_order = sorted(range(n), key=lambda i: sem_scores[i], reverse=True)

    bm25_rank = {idx: rank + 1 for rank, idx in enumerate(bm25_order)}
    sem_rank = {idx: rank + 1 for rank, idx in enumerate(sem_order)}

    # 4. Aggregate via Reciprocal Rank Fusion
    for i, s in enumerate(slices):
        rrf = (1.0 / (k + bm25_rank[i])) + (1.0 / (k + sem_rank[i]))
        s["relevance_score"] = round(float(rrf), 6)

    return sorted(slices, key=lambda x: x["relevance_score"], reverse=True)

```

---

## 6. Endpoint Flow (`app/main.py`)

1. **`POST /find`:**
* Query Tavily (`search_depth="basic"`), filtering out known broken/slow mirrors (`ipns.dweb.link`, `nina.az`).
* Save each result's `(normalized_url, title, content, published_date)` into `search_snippets`.
* Return ranked results with `date`, `trust_score`, and `reason`.


2. **`POST /inspect`:**
* Normalize `url` and check `url_aliases` + `page_slices` in SQLite.
* **On cache miss:** Fetch HTML (1.5 MB cap).
* If fetch fails (`403`, `404`, `502`, timeout, DNS): look up `url` in `search_snippets`. If found, save and return a single fallback slice (`slice_id: "fallback_0"`, `content: snippet`) along with the warning (e.g., `["upstream_403_using_fallback"]`). Always return HTTP `200 OK`.
* If fetch succeeds: slice HTML, embed `f"{heading}\n{content[:500]}"` for each slice using `embed_texts(...)`, and store slices + `embedding.tobytes()` in `page_slices`, plus save `requested_url -> final_redirected_url` in `url_aliases`.


* **Ranking:** Embed `query` (1 vector), load slice embeddings from cache (`np.frombuffer(blob, dtype=np.float32)`), run `rrf_hybrid_rank(...)`, and return `{ url, warnings, full_page_tokens, slices: [{ slice_id, type, heading, preview, token_estimate, relevance_score }] }`.


3. **`POST /open`:**
* Normalize `url`, resolve `canonical_url` via `url_aliases` (falling back to `url` itself), and fetch `(canonical_url, slice_id)` from `page_slices`.
* Return `{ slice_id, type, content, token_count }` in under 20ms.



---

## 7. Quick Verification Steps

1. Start the server (`uvicorn app.main:app --host 127.0.0.1 --port 8787`) and verify `BAAI/bge-small-en-v1.5` downloads/loads once at startup.
2. Test `/inspect` on a blocked URL (like `[https://www.britannica.com/](https://www.britannica.com/)...` after `/find` caches its snippet) and confirm it returns `200 OK` with a warning and `fallback_0`.
3. Test `/inspect` with a semantic mismatch query (e.g., `"API cost"` on a page with heading `"Pricing"`) and confirm the pricing slice ranks #1.
4. Re-run `run-benchmark.sh` and confirm zero `403`, `502`, `413`, or `/open 404` responses in the Uvicorn logs.