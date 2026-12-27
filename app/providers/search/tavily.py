import asyncio
import json
import re
from datetime import datetime, timedelta, timezone

import httpx

from app.config import get_settings
from app.providers.search.adaptive import followup_query, repeated_hosts
from app.services.search_discovery import discovery_query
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
        started = asyncio.get_running_loop().time()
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
        if not domains and not intent.identifiers:
            payload["query"] = discovery_query(query, role)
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
                    return parse_results(json.loads(await read_body(response)), provider_scores=True)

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
                return references + await fetch({"query": query})

            for options in attempts:
                rows = await fetch(options)
                if rows:
                    break
            # Keep a first batch while seeking evidence for a missing comparison side.
            sides = re.split(r"\s+(?:vs\.?|versus)\s+", query, flags=re.I)
            if len(sides) == 2 and get_settings().find_adaptive_search and rows:
                covered = set().union(*(words(r.title + " " + r.snippet[:500]) for r in rows[:5]))
                missing = [side for side in sides if words(side) - covered]
                if len(missing) == 1:
                    budget = min(2.5, self.timeout_seconds - (asyncio.get_running_loop().time() - started) - 0.25)
                    if budget > 0:
                        try:
                            async with asyncio.timeout(budget):
                                extra = await fetch({"query": missing[0], "max_results": 5})
                            return rows + extra
                        except (httpx.HTTPError, OSError, ValueError, AppError):
                            return rows
            if len(attempts) != 1 or not get_settings().find_adaptive_search:
                return rows
            alternate = followup_query(query, payload["query"], rows)
            elapsed = asyncio.get_running_loop().time() - started
            budget = min(3.0, self.timeout_seconds - elapsed - 0.25)
            if not alternate or budget <= 0:
                return rows
            try:
                async with asyncio.timeout(budget):
                    options = {"query": alternate, "max_results": 20}
                    hosts = repeated_hosts(rows)
                    if hosts:
                        options["exclude_domains"] = hosts
                    extra = await fetch(options)
            except (httpx.HTTPError, OSError, ValueError, AppError):
                # A failed optional request must not discard a usable first batch.
                if not rows:
                    raise
                return rows
            for rank, row in enumerate(extra, 1):
                row.batch_rank = rank
            # SearchService canonicalizes links before BM25 and keeps the
            # highest scoring occurrence of a duplicate from either batch.
            return rows + extra
