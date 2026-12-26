"""Run from FLAME with .venv/bin/python scripts/benchmark_find.py [--live].

Offline labels describe synthetic source relevance, not verified page contents.
--live makes five searches (empty scoped searches may retry) including one repeat. Latency includes the
in-process FastAPI request and provider time, excluding server network transit.
"""
import argparse
import asyncio
import json
import sys
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean, median
from time import perf_counter
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.api.dependencies import get_search_service
from app.config import get_settings
from app.main import create_app
from app.providers.search.base import RawSearchResult
from app.providers.search.tavily import TavilySearchProvider
from app.schemas.common import CONTRACT_NAME, MAX_FIND_RESPONSE_BYTES
from app.schemas.find import FindResponse
from app.services.search_service import SearchService

CASES = ROOT / "tests/benchmark/find_cases.json"


def quality(urls, relevant):
    hits = [index for index, url in enumerate(urls, 1) if url in relevant]
    return {
        "precision_at_5": len(set(urls[:5]) & relevant) / 5,
        "reciprocal_rank": 1 / hits[0] if hits else 0,
        "top_hit": int(1 in hits),
    }


def fixture(case, role, today):
    rows, relevant = [], set()
    for path, title, label, *ages in case["candidates"]:
        url = "https://" + path
        stamp = (today - timedelta(days=ages[0])).isoformat() if ages else None
        rows.append(RawSearchResult(url, title, date=stamp))
        if label == (role or "relevant"):
            relevant.add(url)
    return rows, relevant


def url_signal(case, role, urls):
    """URL proxy only. Does not establish factual support or freshness."""
    if not urls:
        return False
    url = urlsplit(urls[0])
    host = url.hostname or ""
    domain = case["publisher"]
    topics = case["topics"][role or "default"]
    return (host == domain or host.endswith("." + domain)) and any(
        token in url.path.lower() for token in topics
    )


async def measure(client, case, role, live):
    today = datetime.now(timezone.utc).date()
    payload = dict(contract=CONTRACT_NAME, query=case["query"], role=role)
    limit = case.get("max_age_days")
    if limit:
        payload["freshness"] = {"max_age_days": limit}
    rows, relevant = fixture(case, role, today)
    provider = nullcontext() if live else patch.object(
        TavilySearchProvider, "search", AsyncMock(return_value=rows)
    )
    with provider:
        start = perf_counter()
        response = await client.post("/find", json=payload)
        elapsed = (perf_counter() - start) * 1000
    response.raise_for_status()
    if len(response.content) > MAX_FIND_RESPONSE_BYTES:
        raise ValueError("Oversized /find response")
    results = FindResponse.model_validate_json(response.content).results
    urls = [r.url for r in results]
    hosts = {urlsplit(url).hostname for url in urls}
    report = dict(query=case["query"], role=role, ms=round(elapsed, 2),
                  count=len(results), hosts=len(hosts), bytes=len(response.content),
                  estimated_tokens=(len(response.content) + 3) // 4, urls=urls)
    if live:
        report["publisher_topic_url"] = url_signal(case, role, urls)
    if limit:
        ages = [(today - datetime.fromisoformat(r.date).date()).days for r in results if r.date]
        report.update(dated=len(ages), unknown=len(results)-len(ages),
                      date_coverage=len(ages) / len(results) if results else None,
                      compliant=sum(0 <= age <= limit for age in ages))
    if live:
        report["top_date_status"] = "not_requested"
        if limit:
            report["top_date_status"] = "unverified"
            if results and results[0].date:
                report["top_date_status"] = "within_limit" if 0 <= ages[0] <= limit else "stale"
    if not live:
        report.update(quality(urls, relevant))
    return report


async def benchmark(live=False):
    if live and not get_settings().tavily_api_key.strip():
        raise SystemExit("Set TAVILY_API_KEY in FLAME/.env first.")
    app = create_app()

    async def service():
        return SearchService()

    # Avoid thread-pool scheduling noise for the synchronous service factory.
    app.dependency_overrides[get_search_service] = service
    runs = []
    cases = json.loads(CASES.read_text())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://benchmark") as client:
        for case in cases:
            for role in case.get("roles", [None]):
                runs.append(await measure(client, case, role, live))
        repeat = await measure(client, cases[0], cases[0]["roles"][0], live)
    summary = {"median_ms": round(median(r["ms"] for r in runs), 2),
               "mean_hosts": mean(r["hosts"] for r in runs),
               "mean_bytes": mean(r["bytes"] for r in runs),
               "mean_estimated_tokens": mean(r["estimated_tokens"] for r in runs)}
    if live:
        summary["publisher_topic_top1"] = mean(int(r["publisher_topic_url"]) for r in runs)
    if not live:
        summary.update(precision_at_5=mean(r["precision_at_5"] for r in runs),
                       mrr=mean(r["reciprocal_rank"] for r in runs),
                       role_accuracy=mean(r["top_hit"] for r in runs if r["role"]))
    return dict(mode="live" if live else "offline", summary=summary, runs=runs, repeat=repeat)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Use five live searches with optional fallback")
    parser.add_argument("--json", action="store_true", help="Include all ranked URLs")
    args = parser.parse_args()
    report = asyncio.run(benchmark(args.live))
    if not args.json:
        for run in [*report["runs"], report["repeat"]]:
            run["first"] = next(iter(run.pop("urls")), None)
    print(json.dumps(report, indent=2))
