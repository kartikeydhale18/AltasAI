import json

import httpx

from app.api.error_handlers import AppError
from app.providers.search.base import RawSearchResult
from app.providers.search.common import parse_results, read_body


class TavilySearchProvider:
    def __init__(self, api_key: str, timeout_seconds: float = 15.0) -> None:
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds

    async def search(self, query: str, role: str | None = None) -> list[RawSearchResult]:
        if not self.api_key:
            raise AppError("unsupported", "Tavily is not configured.", 503)
        async with httpx.AsyncClient(timeout=self.timeout_seconds, trust_env=False) as client:
            async with client.stream(
                "POST", "https://api.tavily.com/search",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={"query": query, "max_results": 20, "include_raw_content": False},
            ) as response:
                return parse_results(json.loads(await read_body(response)))
