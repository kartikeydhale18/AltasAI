"""Evaluate fixed domain/topic targets. Targets are never sent to /find.

Run with python -m scripts.benchmark_find_unseen [original|fresh].
Each run uses live Tavily credits. JSON reports go to the ignored data directory.
"""
import argparse
import asyncio
import json
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import httpx

from app.config import get_settings
from app.main import create_app
from app.providers.search.tavily import TavilySearchProvider
from app.schemas.common import CONTRACT_NAME, MAX_FIND_RESPONSE_BYTES
from app.schemas.find import FindResponse
from scripts.benchmark_find_holdout import CASES, matches

FRESH = [
    ("How do I change the default font in LibreOffice Writer?", "libreoffice.org", "font|style", ""),
    ("How do I schedule a meeting in Zoom?", "zoom.com", "schedul|meeting", ""),
    ("How do I export my calendar from Proton Calendar?", "proton.me", "export", ""),
    ("What are the seller fees on Etsy?", "etsy.com", "fees|selling", "finance"),
    ("Where can I get UK historical inflation data?", "ons.gov.uk", "inflation|consumer.price|cpi", "finance"),
    ("What does DigitalOcean Spaces storage cost per month?", "digitalocean.com", "pricing|cost", "finance"),
    ("How do I enable automatic HTTPS in Caddy?", "caddyserver.com", "https|tls", "engineering"),
    ("Lua string.gsub pattern matching", "lua.org", "manual|pattern|string", "engineering"),
    ("How to set a custom port in Vite dev server", "vite.dev", "server|port", "engineering"),
    ("How do I enable login alerts on Facebook?", "facebook.com", "alert|login", "security"),
    ("What is the Android private space feature?", "support.google.com", "private.space", "security"),
    ("How do I turn on end-to-end encrypted backups for WhatsApp?", "whatsapp.com", "backup|encrypt", "security"),
    ("Where can I download global life expectancy data from WHO?", "who.int", "life.expectancy|mortality", ""),
    ("What is the primary objective of the ESA Euclid mission?", "esa.int", "euclid", ""),
    ("How can I search arXiv using its API?", "arxiv.org", "api|query", ""),
]


async def run(group):
    if not get_settings().tavily_api_key:
        raise SystemExit("Missing TAVILY_API_KEY")
    output = Path(f"data/find-{group}-reranked.json")
    output.parent.mkdir(exist_ok=True)
    rows = []
    fetch = TavilySearchProvider.search
    candidates = []

    async def record(provider, query, role=None):
        batch = await fetch(provider, query, role)
        candidates.extend(batch)
        return batch

    transport = httpx.ASGITransport(app=create_app())
    with patch.object(TavilySearchProvider, "search", record):
        async with httpx.AsyncClient(transport=transport, base_url="http://benchmark") as client:
            for query, domain, topic, role in CASES if group == "original" else FRESH:
                candidates.clear()
                start = perf_counter()
                response = await client.post("/find", json=dict(
                    contract=CONTRACT_NAME, query=query, role=role or None))
                ms = round(1000 * (perf_counter() - start))
                if "Retry-After" in response.headers:
                    raise SystemExit("Rate limited. Partial results saved.")
                results = FindResponse.model_validate_json(response.content).results if response.is_success else []

                def rank(items):
                    return next((i for i, r in enumerate(items, 1)
                                 if matches(r.url, r.title, domain, topic)), None)

                rows.append(dict(query=query, role=role, expected=domain, rank=rank(results),
                                 provider_rank=rank(candidates), count=len(candidates), ms=ms,
                                 status=response.status_code, bytes=len(response.content),
                                 within_budget=len(response.content) <= MAX_FIND_RESPONSE_BYTES,
                                 top5=[(r.title, r.url) for r in results[:5]]))
                output.write_text(json.dumps(rows, indent=2))
                print(len(rows), rank(candidates), rank(results), flush=True)
    for key in ("provider_rank", "rank"):
        print(key, {k: sum((r[key] or 999) <= k for r in rows) for k in (1, 5, 10, 20)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("group", choices=["original", "fresh"])
    asyncio.run(run(parser.parse_args().group))
