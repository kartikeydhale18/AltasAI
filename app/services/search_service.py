import asyncio
import re
from collections import Counter
from urllib.parse import urlsplit
from datetime import datetime, timezone

import httpx

from app.api.error_handlers import AppError
from app.config import get_settings
from app.providers.search.adaptive import strong_candidate
from app.providers.search.cooldown import ProviderCooldown
from app.providers.search.cpp import reference_topic, vector_topics
from app.providers.search.supplied_url import SuppliedSearchURLProvider
from app.providers.search.tavily import TavilySearchProvider
from app.repositories.snippet_repository import SnippetRepository
from app.schemas.common import MAX_FIND_RESPONSE_BYTES
from app.schemas.find import FindResponse, FindResult, FreshnessFilter, SearchSource
from app.services.search_discovery import discovery_score
from app.services.search_constraints import Constraints
from app.services.search_intent import query_terms, related_terms, role_keywords, words
from app.services.search_scoring import bm25_scores, candidate
from app.utils.url_utils import canonicalize_url


class SearchService:
    def __init__(self):
        self.cooldown = ProviderCooldown()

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
                                                     freshness.max_age_days if freshness else None,
                                                     cooldown=self.cooldown))
            async with asyncio.timeout(cfg.http_timeout_seconds):
                rows = await provider.search(query, role)
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as exc:
            raise AppError("internal", "Search provider request failed.", 502) from exc

        constraints = Constraints.parse(query)
        topics = vector_topics(query)
        terms = query_terms(query)
        related = set(related_terms(query))
        comparison = bool(terms & {"vs", "versus", "compare", "comparison"})
        if comparison:
            terms = terms - {"vs", "versus", "compare", "comparison", "for", "and"} or terms
        sides = [
            words(part) - {"for", "and"} for part in re.split(
                r"\b(?:vs|versus)\b", query, flags=re.IGNORECASE, maxsplit=1
            )
        ] if comparison else []
        role_terms = set(role_keywords(role)) or words(role or "")
        today = datetime.now(timezone.utc).date()
        best = {}
        for position, row in enumerate(rows, 1):
            item = candidate(row, terms, role_terms, today,
                             freshness.max_age_days if freshness else None, related=related)
            if item:
                key, score, result = item
                if source is None and row.raw_score is not None:
                    score += discovery_score(query, row, result, row.batch_rank or position)
                score += constraints.adjust(result, row.snippet, terms)
                topic = reference_topic(result.url) if topics else None
                if topic in topics:
                    # Group legacy aliases by operation, retaining the best actual URL.
                    key = ("cpp", topic)
                    score += 0.4 + 0.2 * result.url.startswith("https://")
                    result.why = f"C++ reference for {topic}"
                    result.trust = max(result.trust, 0.85)
                if len(sides) == 2:
                    url = urlsplit(result.url)
                    heading = words(result.title + " " + url.hostname + url.path)
                    # A comparison needs primary pages for each side, even when
                    # an individual page never mentions the other product.
                    if any(side and side <= heading for side in sides):
                        score += 0.08 * result.trust
                previous = best.get(key)
                if previous is None or (score, -len(result.url)) > (previous[0], -len(previous[1].url)):
                    best[key] = score, result, row

        # Keep primary lexical scores stable when the second batch is noisy.
        lexical = {}
        for secondary in (False, True):
            group = [(key, row) for key, (_, _, row) in best.items()
                     if (row.batch_rank is not None) == secondary]
            scores = bm25_scores([row for _, row in group], terms | related)
            lexical.update((key, value) for (key, _), value in zip(group, scores, strict=True))
        primary_count = sum(row.batch_rank is None for _, _, row in best.values())
        secondary_urls = {result.url for _, result, row in best.values() if row.batch_rank}
        if primary_count >= cfg.max_find_results:
            # With a full first page, only admit a corroborated new source.
            secondary_urls = {result.url for _, result, row in best.values()
                              if row.batch_rank and strong_candidate(row, terms)}

        # A bounded boost breaks close ties without overriding role or trust signals.
        ranked = [
            (score + cfg.weight_relevance * 0.15 * lexical[key], result)
            for key, (score, result, row) in best.items()
            if row.batch_rank is None or result.url in secondary_urls
        ]
        results = []
        # Prefer another host among near ties, without a hard quota on primary sources.
        counts = Counter()
        remaining = [(score, result, urlsplit(result.url).hostname) for score, result in ranked]
        uncovered = terms.copy() if comparison else set()

        def priority(item):
            score, result, host = item
            novelty = 0
            if results and uncovered:
                covered = words(result.title + " " + host + urlsplit(result.url).path)
                novelty = 0.12 * len(covered & uncovered) / len(uncovered)
            # Keep relevance, freshness, role, and trust balanced in the combined score.
            return score + novelty - 0.015 * min(3, counts[host])

        while remaining:
            index = max(range(len(remaining)), key=lambda i: priority(remaining[i]))
            _, result, host = remaining.pop(index)
            payload = FindResponse(results=[*results, result]).model_dump_json()
            if len(payload.encode()) <= MAX_FIND_RESPONSE_BYTES:
                results.append(result)
                counts[host] += 1
                if result.url in secondary_urls and primary_count >= cfg.max_find_results:
                    remaining = [item for item in remaining if item[1].url not in secondary_urls]
                if uncovered:
                    uncovered -= words(result.title + " " + host + urlsplit(result.url).path)
            if len(results) == cfg.max_find_results:
                break
        snippet_items: list[tuple[str, str, str, str | None]] = []
        for _, result, row in best.values():
            if row.snippet:
                try:
                    norm_url = canonicalize_url(result.url)
                except ValueError:
                    norm_url = result.url
                snippet_items.append((norm_url, result.title, row.snippet, result.date))
        SnippetRepository().save_snippets(snippet_items)
        return results
