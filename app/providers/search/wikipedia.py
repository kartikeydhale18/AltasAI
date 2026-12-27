"""Public Wikipedia search for reference questions when the primary quota is exhausted."""
from contextlib import nullcontext
import html
import json
import re
import unicodedata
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


_SUBJECT_PATTERNS = (
    r"who (?:wrote|authored|created|designed|developed) (.+)",
    r"when did (.+?) (?:first )?open",
    r"(?:what is |what's )?(?:the )?(?:atomic number|capital city|capital|author) of (.+)",
    r"(.+? programming language) (?:creator|designer|developer)",
    r"(.+?) (?:atomic number|opening date)",
)


def title_key(title: str) -> str:
    """Ignore title punctuation while distinguishing C, C++ and C#."""
    text = unicodedata.normalize("NFKC", title).casefold().replace("_", " ")
    return " ".join(re.findall(r"[\w+#]+", text))


def title_bonus(subject: str, title: str) -> float:
    key = title_key(subject)
    if not key:
        return 0.0
    candidate = title_key(title)
    if key == candidate:
        return 0.75
    # A work may have a qualified title such as 'Dune (novel)'.
    if candidate == key + " novel":
        return 0.45
    return 0.0


def reference_query(query: str) -> str:
    """Extract the subject of a reference question for Wikipedia title discovery."""
    text = query.strip().rstrip("?").strip()
    if len(text) <= 250:
        for pattern in _SUBJECT_PATTERNS:
            found = re.fullmatch(pattern, text, re.I)
            if found:
                subject = found[1].strip(" “”\"")
                if subject:
                    return subject
    match = _ATTRIBUTE.search(query)
    if match:
        if match.group().casefold() == "population":
            return query[:match.end()].strip()
        subject = query[:match.start()].strip(" ,:-")
        if 1 <= len(subject.split()) <= 8 and not re.search(r"[?;]", subject):
            return subject
    return query[:250]


class WikipediaSearchProvider:
    def __init__(self, timeout_seconds: float = 4, user_agent: str = "FLAME/1.0",
                 client: httpx.AsyncClient | None = None):
        self.client = client
        self.timeout_seconds = timeout_seconds
        self.user_agent = user_agent

    async def search(self, query: str, role: str | None = None) -> list[RawSearchResult]:
        subject = reference_query(query)
        params = {"action": "query", "list": "search", "srsearch": subject,
                  "srlimit": 10, "format": "json", "utf8": 1}
        context = nullcontext(self.client) if self.client else httpx.AsyncClient()
        async with context as client:
            # The shared client is dedicated to serialized public searches.
            client.cookies.clear()
            async with client.stream("GET", "https://en.wikipedia.org/w/api.php", params=params,
                                     timeout=self.timeout_seconds,
                                     headers={"User-Agent": self.user_agent}) as response:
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
        return sorted(results, key=lambda row: -title_bonus(subject, row.title))
