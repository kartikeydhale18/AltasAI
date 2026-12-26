import asyncio
from datetime import datetime, timezone

import httpx

from app.api.error_handlers import AppError
from app.config import get_settings
from app.providers.search.supplied_url import SuppliedSearchURLProvider
from app.providers.search.tavily import TavilySearchProvider
from app.schemas.common import MAX_FIND_RESPONSE_BYTES
from app.schemas.find import FindResponse, FindResult, FreshnessFilter, SearchSource
from app.services.search_intent import role_keywords, words
from app.services.search_scoring import candidate


class SearchService:
    async def find_sources(
        self,
        query: str,
        role: str | None = None,
        freshness: FreshnessFilter | None = None,
        source: SearchSource | None = None,
    ) -> list[FindResult]:
        cfg = get_settings()
        if not query.strip():
            raise AppError("unsupported", "Query cannot be blank.", 422)
        try:
            provider = (SuppliedSearchURLProvider(source.search_url, cfg.http_timeout_seconds)
                        if source else TavilySearchProvider(cfg.tavily_api_key, cfg.http_timeout_seconds,
                                                     freshness.max_age_days if freshness else None))
            async with asyncio.timeout(cfg.http_timeout_seconds):
                rows = await provider.search(query, role)
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as exc:
            raise AppError("internal", "Search provider request failed.", 502) from exc

        terms = words(query)
        role_terms = set(role_keywords(role)) or words(role or "")
        today = datetime.now(timezone.utc).date()
        best = {}
        for row in rows:
            item = candidate(row, terms, role_terms, today,
                             freshness.max_age_days if freshness else None)
            if item:
                key, score, result = item
                if key not in best or score > best[key][0]:
                    best[key] = score, result

        results = []
        for _, result in sorted(best.values(), key=lambda pair: -pair[0]):
            payload = FindResponse(results=[*results, result]).model_dump_json()
            if len(payload.encode()) <= MAX_FIND_RESPONSE_BYTES:
                results.append(result)
            if len(results) == cfg.max_find_results:
                break
        return results
