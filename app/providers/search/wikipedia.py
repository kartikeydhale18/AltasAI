"""Public Wikipedia search for reference questions when the primary quota is exhausted."""
import html
import json
import re
from urllib.parse import quote

import httpx

from app.providers.search.base import RawSearchResult
from app.providers.search.common import read_body


_ATTRIBUTE = re.compile(
    r"\b(?:birth date|date of birth|death date|population|revenue|net income|"
    r"annual revenue|release history|release date|founding date|capital city)\b", re.I
)


def is_reference_query(query: str) -> bool:
    return len(query) <= 250 and bool(_ATTRIBUTE.search(query))


def reference_query(query: str) -> str:
    """Use an explicit subject before a trailing attribute for title discovery."""
    match = _ATTRIBUTE.search(query)
    if match:
        if match.group().casefold() == "population":
            return query[:match.end()].strip()
        subject = query[:match.start()].strip(" ,:-")
        if 1 <= len(subject.split()) <= 8 and not re.search(r"[?;]", subject):
            return subject
    return query[:250]


class WikipediaSearchProvider:
    def __init__(self, timeout_seconds: float = 4, user_agent: str = "FLAME/1.0"):
        self.timeout_seconds = timeout_seconds
        self.user_agent = user_agent

    async def search(self, query: str, role: str | None = None) -> list[RawSearchResult]:
        subject = reference_query(query)
        params = {"action": "query", "list": "search", "srsearch": subject,
                  "srlimit": 10, "format": "json", "utf8": 1}
        async with httpx.AsyncClient(timeout=self.timeout_seconds,
                                     headers={"User-Agent": self.user_agent}) as client:
            async with client.stream("GET", "https://en.wikipedia.org/w/api.php", params=params) as response:
                payload = json.loads(await read_body(response))
            data = payload.get("query") if isinstance(payload, dict) else None
            rows = data.get("search") if isinstance(data, dict) else None
            if not isinstance(rows, list):
                raise ValueError("Invalid Wikipedia response")
        results = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            title = row.get("title", "")
            pageid = row.get("pageid")
            if not isinstance(title, str) or not title.strip() or type(pageid) is not int or pageid <= 0:
                continue
            snippet = html.unescape(re.sub(r"<[^>]*>", "", str(row.get("snippet") or "")))
            results.append(RawSearchResult(
                url="https://en.wikipedia.org/wiki/" + quote(title.replace(" ", "_"), safe="():_-"), title=title,
                snippet=snippet, source_name="Wikipedia"))
        return sorted(results, key=lambda row: row.title.casefold() != subject.casefold())
