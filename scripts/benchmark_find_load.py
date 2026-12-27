"""Offline ASGI load check: .venv/bin/python -m scripts.benchmark_find_load

Uses real /find routing and ranking with a simulated 50 ms Tavily call.
Times include application scheduling but exclude network and server overhead.
"""
import asyncio
import json
import math
from time import perf_counter
from unittest.mock import patch

import httpx

from app.main import create_app
from app.providers.search.base import RawSearchResult
from app.providers.search.tavily import TavilySearchProvider
from app.schemas.common import CONTRACT_NAME, MAX_FIND_RESPONSE_BYTES
from app.schemas.find import FindResponse


async def scenario(name, distinct, warm=False, total=100, concurrency=25):
    calls = 0

    async def provider(self, query, role=None):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return [RawSearchResult(f"https://example.org/{query}/{i}", f"{query} reference {i}")
                for i in range(20)]

    transport = httpx.ASGITransport(app=create_app(), raise_app_exceptions=False)
    limit = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(transport=transport, base_url="http://benchmark") as client:
        async def request(i):
            async with limit:
                query = f"widget{i % distinct}"
                start = perf_counter()
                response = await client.post("/find", json={"contract": CONTRACT_NAME, "query": query})
                elapsed = 1000 * (perf_counter() - start)
                response.raise_for_status()
                results = FindResponse.model_validate_json(response.content).results
                if (len(response.content) > MAX_FIND_RESPONSE_BYTES or not results
                        or any(f"/{query}/" not in r.url for r in results)):
                    raise ValueError("Unexpected response size or cross-query result")
                return elapsed

        with patch.object(TavilySearchProvider, "search", provider):
            if warm:
                await request(0)
                calls = 0
            started = perf_counter()
            samples = sorted(await asyncio.gather(*(request(i) for i in range(total))))
            duration = perf_counter() - started
    return dict(case=name, requests=total, concurrency=concurrency, provider_calls=calls,
                p95_ms=round(samples[math.ceil(total * .95) - 1], 2),
                requests_per_second=round(total / duration, 1))


async def main():
    for name, distinct, warm in [("cold", 1, False), ("warm", 1, True),
                                 ("mixed", 5, False), ("unique", 100, False)]:
        print(json.dumps(await scenario(name, distinct, warm)))


if __name__ == "__main__":
    asyncio.run(main())
