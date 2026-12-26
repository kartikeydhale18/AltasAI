import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx

from app.services.search_constraints import Constraints
from app.services.search_intent import expand_query, preferred_domains, words

from app.api.error_handlers import AppError
from app.providers.search.cooldown import ProviderCooldown, retry_seconds
from app.providers.search.cpp import DOMAINS, reference_topic, vector_topics
from app.providers.search.base import RawSearchResult
from app.providers.search.common import parse_results, read_body


class TavilySearchProvider:
    def __init__(self, api_key: str, timeout_seconds: float = 15.0,
                 max_age_days: int | None = None, *,
                 cooldown: ProviderCooldown | None = None) -> None:
        self.cooldown = cooldown or ProviderCooldown()
        self.api_key = api_key
        self.max_age_days = max_age_days
        self.timeout_seconds = timeout_seconds

    async def search(self, query: str, role: str | None = None) -> list[RawSearchResult]:
        if not self.api_key:
            raise AppError("unsupported", "Tavily is not configured.", 503)
        self.cooldown.check()
        payload = {"query": expand_query(query, role), "max_results": 20,
                   "include_raw_content": False}
        if self.max_age_days:
            today = datetime.now(timezone.utc).date()
            if self.max_age_days < today.toordinal():
                cutoff = today - timedelta(days=self.max_age_days)
                payload["start_date"] = cutoff.isoformat()
        domains = preferred_domains(query, role)
        intent = Constraints.parse(query)
        if intent.identifiers and not domains:
            domains = preferred_domains(query + " official", role)
        if intent.direction and len(query) < 300:
            start, end = intent.direction
            payload["query"] = f'{query} upgrade "{start}" "{end}"'
        attempts = []
        if self.max_age_days and words(query) & {"release", "releases", "changelog"}:
            attempts.append({"topic": "news"})
        attempts.append({})
        if domains:
            attempts = [dict(options, include_domains=domains) for options in attempts]
            attempts.append({})
        async with httpx.AsyncClient(timeout=self.timeout_seconds, trust_env=False) as client:
            async def fetch(options):
                self.cooldown.check()
                async with client.stream(
                    "POST", "https://api.tavily.com/search",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={**payload, **options},
                ) as response:
                    if response.status_code == 429:
                        self.cooldown.check(retry_seconds(response.headers.get("Retry-After")))
                    return parse_results(json.loads(await read_body(response)))

            topics = vector_topics(query)
            if topics:
                batches = await asyncio.gather(*(
                    fetch({"query": topic + " C++ reference", "include_domains": list(DOMAINS),
                           "max_results": 10}) for topic in topics
                ), return_exceptions=True)
                for batch in batches:
                    if isinstance(batch, AppError) and batch.retry_after is not None:
                        raise batch
                references = [row for batch in batches if isinstance(batch, list)
                              for row in batch if reference_topic(row.url) in topics]
                if all(any(reference_topic(r.url) == t for r in references) for t in topics):
                    return references
                # Preserve partial coverage while looking for the missing operation.
                return references + await fetch({})

            for options in attempts:
                rows = await fetch(options)
                if rows:
                    return rows
        return []
