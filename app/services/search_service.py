import asyncio
import re
from time import monotonic
from collections import Counter, OrderedDict
from urllib.parse import urlsplit
from datetime import datetime, timezone

import httpx

from app.api.error_handlers import AppError
from app.config import get_settings
from app.benchmark_trace import record
from app.services.search_intent import primary_sources, document_links
from app.providers.search.adaptive import strong_candidate
from app.providers.search.cooldown import ProviderCooldown, retry_seconds
from app.providers.search.cpp import reference_topic, vector_topics
from app.providers.search.supplied_url import SuppliedSearchURLProvider
from app.providers.search.tavily import TavilySearchProvider
from app.providers.search.wikipedia import WikipediaSearchProvider, is_reference_query, reference_query, title_bonus
from app.schemas.common import MAX_FIND_RESPONSE_BYTES
from app.schemas.find import FindResponse, FindResult, FreshnessFilter, SearchSource
from app.services.search_discovery import discovery_score
from app.services.search_constraints import Constraints
from app.services.search_intent import publisher_match, query_terms, related_terms, role_keywords, words
from app.services.search_scoring import bm25_scores, candidate


class SearchService:
    def __init__(self):
        self.cooldown = ProviderCooldown()
        self.quota_until = 0.0
        self.wiki_cooldown = ProviderCooldown()
        self.wiki_next = 0.0
        self.wiki_client = None
        self.wiki_entries = OrderedDict()
        self.wiki_lock = asyncio.Lock()

    async def _wiki_search(self, query, role, cfg, public_lookup):
        record(provider="wikipedia")
        provider = WikipediaSearchProvider(min(4, cfg.http_timeout_seconds), cfg.user_agent, self.wiki_client)
        # Only the subject is sent to Wikipedia. Re-score the original rows
        # for each query, role and freshness filter on every hit.
        subject = reference_query(query)
        ttl = min(300, cfg.cache_ttl_seconds) if public_lookup and cfg.cache_enabled else 0

        def cached():
            if ttl and subject in self.wiki_entries:
                expires, rows = self.wiki_entries[subject]
                if expires > monotonic():
                    self.wiki_entries.move_to_end(subject)
                    return rows
                del self.wiki_entries[subject]

        if rows := cached():
            return rows
        # Serialize starts per app. Recheck backoff after waiting behind another request.
        for attempt in range(2):
            async with self.wiki_lock:
                if rows := cached():
                    return rows
                self.wiki_cooldown.check()
                delay = self.wiki_next - monotonic()
                if delay > 0:
                    await asyncio.sleep(delay)
                self.wiki_next = monotonic() + cfg.wikipedia_min_interval_seconds
                try:
                    rows = await provider.search(query, role)
                    if ttl and rows:
                        self.wiki_entries[subject] = (monotonic() + ttl, rows)
                        if len(self.wiki_entries) > cfg.find_cache_capacity:
                            self.wiki_entries.popitem(last=False)
                    return rows
                except httpx.HTTPStatusError as exc:
                    status = exc.response.status_code
                    header = exc.response.headers.get("Retry-After")
                    if status == 429 or (status >= 500 and header is not None):
                        self.wiki_cooldown.check(retry_seconds(header))
                    if attempt or status not in (502, 503, 504):
                        raise
                except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError):
                    if attempt:
                        raise
            await asyncio.sleep(0.25)

    async def _search_with_fallback(self, provider, query, role, cfg, public_lookup=True):
        record(provider="tavily")
        if not cfg.wikipedia_fallback_enabled:
            return await provider.search(query, role)
        # Reserve time for public reference lookups only. Arbitrary technical
        # searches should not silently switch sources on a transient outage.
        reference = is_reference_query(query)
        if monotonic() >= self.quota_until:
            try:
                if reference:
                    async with asyncio.timeout(cfg.http_timeout_seconds * 0.65):
                        return await provider.search(query, role)
                return await provider.search(query, role)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                record(primary_status=status)
                header = exc.response.headers.get("Retry-After")
                if status in (432, 433):
                    # Honour a provider-supplied retry time. Without one,
                    # probe again after a minute so a restored quota can recover.
                    delay = retry_seconds(header) if header else 60
                    self.quota_until = max(self.quota_until, monotonic() + max(1, delay))
                elif not reference or status not in (502, 503, 504) or header is not None:
                    raise
            except (TimeoutError, httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError):
                if not reference:
                    raise
            except AppError as exc:
                if exc.retry_after is None:
                    raise
                self.quota_until = max(self.quota_until, monotonic() + max(1, exc.retry_after))
        links = list(document_links(query))
        if links:
            record(provider="identifier")
            return links
        if primary_sources(query):
            raise AppError("internal", "Primary document search unavailable.", 502)
        return await self._wiki_search(query, role, cfg, public_lookup)

    async def find_sources(
        self,
        query: str,
        role: str | None = None,
        freshness: FreshnessFilter | None = None,
        source: SearchSource | None = None,
        public_lookup: bool = True,
        account=None,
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
                if source:
                    record(provider="supplied")
                    provider.account = account
                    rows = await provider.search(query, role)
                else:
                    rows = await self._search_with_fallback(provider, query, role, cfg, public_lookup)
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError) as exc:
            raise AppError("internal", "Search provider request failed.", 502) from exc

        if not source:
            existing_urls = {r.url for r in rows}
            rows = [*rows, *(r for r in document_links(query) if r.url not in existing_urls)]
        record(candidates=len(rows))
        targets = primary_sources(query) if not source else ()
        constraints = Constraints.parse(query)
        topics = vector_topics(query)
        terms = query_terms(query)
        related = set(related_terms(query))
        comparison = bool(terms & {"vs", "versus", "compare", "comparison"})
        if comparison:
            terms = terms - {"vs", "versus", "compare", "comparison", "for", "and"} or terms
        sides = []
        if comparison:
            subject_query = re.sub(r"^\s*(?:compare|comparison of)\s+", "", query, flags=re.I)
            separator = r"\b(?:vs|versus)\b"
            if subject_query != query:
                separator = r"\b(?:vs|versus|and)\b"
            parts = re.split(separator, subject_query, flags=re.I, maxsplit=1)
            if len(parts) == 2:
                sides = [words(part) - {"for", "and", "compare", "comparison", "of"}
                         for part in parts]
        role_terms = set(role_keywords(role)) or words(role or "")
        today = datetime.now(timezone.utc).date()
        best = {}
        subject_title = reference_query(query)
        for position, row in enumerate(rows, 1):
            item = candidate(row, terms, role_terms, today,
                             freshness.max_age_days if freshness else None, related=related)
            if item:
                key, score, result = item
                if targets:
                    link = urlsplit(result.url)
                    if any(link.hostname == d or link.hostname.endswith("." + d) for d in targets):
                        score += 0.35
                        if link.hostname == "www.rfc-editor.org" and link.path.endswith(".html"):
                            score += 0.35
                        if targets == ("sec.gov",):
                            years = set(re.findall(r"(?:19|20)\d{2}", query))
                            if any(y in result.title or y in link.path for y in years):
                                score += 0.2
                        if targets == ("sec.gov",) and "/archives/edgar/data/" in link.path.lower():
                            score += 0.18
                            if re.search(r"\b(?:exhibit|ex-\d+|10-q|8-k)\b", result.title, re.I):
                                score -= 0.5
                if row.source_name == "Wikipedia":
                    score += 0.3 / position
                    # Prefer the article about the requested subject over
                    # articles that merely mention the same words.
                    score += title_bonus(subject_title, row.title)
                if source is None and row.raw_score is not None:
                    score += discovery_score(query, row, result, row.batch_rank or position)
                score += constraints.adjust(result, row.snippet, terms)
                # Explicit documentation requests favor matching publisher references.
                if terms & {"documentation", "docs", "reference"}:
                    link = urlsplit(result.url)
                    if (publisher_match(link.hostname, terms)
                            and (link.hostname.startswith(("docs.", "learn."))
                                 or {"docs", "reference", "documentation"} & words(link.path))):
                        subject = terms - {"documentation", "docs", "reference"}
                        evidence = words(result.title + " " + link.path + " " + row.snippet[:2000])
                        if len(subject & evidence) >= min(2, len(subject)):
                            score += cfg.weight_relevance * 0.4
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
        missing_sides = {i for i, side in enumerate(sides) if side}

        excluded = re.findall(r"\bwithout\s+([\w-]+)", query, re.I)

        def priority(item):
            score, result, host = item
            novelty = 0
            if results and uncovered:
                covered = words(result.title + " " + host + urlsplit(result.url).path)
                novelty = 0.12 * len(covered & uncovered) / len(uncovered)
            if missing_sides:
                heading = words(result.title + " " + host + urlsplit(result.url).path)
                if any(sides[i] <= heading for i in missing_sides):
                    novelty += 0.15
            # Known stale dates were filtered by candidate(). Keep the preference
            # for verified dates bounded so it cannot override a strong topic match.
            date_bonus = 0.05 if freshness and result.date else 0.0
            conflict = any(
                re.search(r"\bwith\s+" + re.escape(term) + r"\b", result.title, re.I)
                for term in excluded
            )
            # The weighted score already includes trust. Use displayed trust
            # to break ties without overriding a closer match to the query.
            adjusted = score + novelty - 0.015 * min(3, counts[host])
            return (not conflict, adjusted + date_bonus, result.trust)

        while remaining:
            index = max(range(len(remaining)), key=lambda i: priority(remaining[i]))
            _, result, host = remaining.pop(index)
            payload = FindResponse(results=[*results, result]).model_dump_json()
            if len(payload.encode()) <= MAX_FIND_RESPONSE_BYTES:
                results.append(result)
                counts[host] += 1
                heading = words(result.title + " " + host + urlsplit(result.url).path)
                missing_sides = {i for i in missing_sides if not sides[i] <= heading}
                if result.url in secondary_urls and primary_count >= cfg.max_find_results:
                    remaining = [item for item in remaining if item[1].url not in secondary_urls]
                if uncovered:
                    uncovered -= words(result.title + " " + host + urlsplit(result.url).path)
            if len(results) == cfg.max_find_results:
                break
        record(returned=len(results), distinct_hosts=len(counts))
        return results
