import json
from datetime import datetime, timedelta, timezone

import httpx

from app.services.search_intent import expand_query, preferred_domains

from app.api.error_handlers import AppError
from app.providers.search.base import RawSearchResult
from app.providers.search.common import parse_results, read_body


class TavilySearchProvider:
    def __init__(self, api_key: str, timeout_seconds: float = 15.0,
                 max_age_days: int | None = None) -> None:
        self.api_key = api_key
        self.max_age_days = max_age_days
        self.timeout_seconds = timeout_seconds

    async def search(self, query: str, role: str | None = None) -> list[RawSearchResult]:
        if not self.api_key:
            raise AppError("unsupported", "Tavily is not configured.", 503)
        payload = {"query": expand_query(query, role), "max_results": 20,
                   "include_raw_content": False}
        if self.max_age_days:
            today = datetime.now(timezone.utc).date()
            if self.max_age_days < today.toordinal():
                cutoff = today - timedelta(days=self.max_age_days)
                payload["start_date"] = cutoff.isoformat()
                if "release" in query.lower() and len(payload["query"]) < 380:
                    payload["query"] += f" latest {today.year}"
        domains = preferred_domains(query, role)
        async with httpx.AsyncClient(timeout=self.timeout_seconds, trust_env=False) as client:
            for scope in ([domains, []] if domains else [[]]):
                async with client.stream(
                    "POST", "https://api.tavily.com/search",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={**payload, **({"include_domains": scope} if scope else {})},
                ) as response:
                    rows = parse_results(json.loads(await read_body(response)))
                if rows:
                    return rows
        return []
