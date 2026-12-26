"""Paired live evaluation: python -m scripts.benchmark_find_adaptive.

Set FIND_ADAPTIVE_SEARCH=true for this benchmark. Use identical first batches for the baseline and adaptive rankings. The fixed
45 questions are evaluation data, not new blind cases. Targets only score outputs.
"""
import asyncio
import json
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch

import httpx

from app.config import get_settings
from app.main import create_app
from app.providers.search.tavily import TavilySearchProvider
from app.schemas.common import CONTRACT_NAME, MAX_FIND_RESPONSE_BYTES
from app.schemas.find import FindResponse
from app.services.search_service import SearchService
from scripts.benchmark_find_unseen import CASES, FRESH, matches


async def main():
    cfg = get_settings()
    if not cfg.tavily_api_key or not cfg.find_adaptive_search:
        raise SystemExit("Configure Tavily and enable adaptive search.")
    output = Path("data/find-adaptive.json")
    output.parent.mkdir(exist_ok=True)
    records = []
    send = httpx.AsyncHTTPTransport.handle_async_request
    search = TavilySearchProvider.search

    async def timed_send(self, request, **kwargs):
        starts.append(perf_counter())
        return await send(self, request, **kwargs)

    async def capture(self, query, role=None):
        batch = await search(self, query, role)
        primary.extend(r for r in batch if r.batch_rank is None)
        return batch

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()),
                                 base_url="http://benchmark") as client:
        for query, domain, topic, role in CASES + FRESH:
            primary, starts = [], []
            payload = dict(contract=CONTRACT_NAME, query=query, role=role or None)
            with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", timed_send), \
                    patch.object(TavilySearchProvider, "search", capture):
                start = perf_counter()
                resp = await client.post("/find", json=payload)
                end = perf_counter()
            resp.raise_for_status()
            assert len(resp.content) <= MAX_FIND_RESPONSE_BYTES
            results = FindResponse.model_validate_json(resp.content).results
            with patch.object(TavilySearchProvider, "search", return_value=primary):
                baseline = await SearchService().find_sources(query, role or None)

            def rank(items):
                return next((i for i, r in enumerate(items, 1)
                             if matches(r.url, r.title, domain, topic)), None)

            records.append(dict(query=query, expected=domain, before=rank(baseline), after=rank(results),
                                calls=len(starts), ms=round((end-start)*1000),
                                extra_ms=round((end-starts[1])*1000) if len(starts)>1 else 0,
                                first=results[0].url if results else None))
            output.write_text(json.dumps(records, indent=2))
            print(len(records), len(starts), rank(baseline), rank(results), flush=True)
    for group in [records[:30], records[30:], records]:
        print(len(group), "queries", sum(r["calls"] for r in group), "calls",
              median(r["ms"] for r in group), "median ms")
        for key in ["before", "after"]:
            print(key, [sum((r[key] or 999) <= k for r in group) for k in (1, 5, 10)])


if __name__ == "__main__":
    asyncio.run(main())
