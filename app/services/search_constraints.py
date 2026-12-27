"""Preserve intent lost when a search query is reduced to a bag of words."""
import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from app.services.search_intent import publisher_match, words

IDENTIFIER = re.compile(r"\b[^\W\d_][\w]*_[\w]+\b")
DIRECTION = re.compile(
    r"\bv?(\d+(?:\.\d+)+)(?:\s+lts)?\s*(?:to\s+|[-=]>\s*|→\s*)v?(\d+(?:\.\d+)+)\b", re.I
)
PREVIEW = re.compile(
    r"\b(?:alpha|beta|preview|pre[- ]?release|release candidate|rc)\b"
    r"|\d+\.\d+(?:\.\d+)?[-.]?(?:a|b|rc|alpha|beta)\d*\b", re.I
)


@dataclass(frozen=True)
class Constraints:
    phrases: tuple[str, ...]
    identifiers: frozenset[str]
    direction: tuple[str, str] | None
    stable: bool
    latest: bool

    @classmethod
    def parse(cls, query: str):
        query = query.replace("“", '"').replace("”", '"')
        terms = words(query)
        match = DIRECTION.search(query)
        return cls(
            tuple(" ".join(p.lower().split()) for p in re.findall(r'"([^"]+)"', query) if p.strip()),
            frozenset(IDENTIFIER.findall(query.lower())),
            match.groups() if match else None,
            "stable" in terms and not PREVIEW.search(query),
            bool(terms & {"latest", "current"}),
        )

    def adjust(self, result, snippet: str, terms: set[str]) -> float:
        if not (self.phrases or self.identifiers or self.direction or self.stable):
            return 0
        url = urlsplit(result.url)
        title = result.title.lower()
        path = unquote(url.path).lower()
        snippet = " ".join(snippet[:2000].lower().split())
        reasons = []
        delta = 0.0
        if self.phrases:
            if all(any(re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", field)
                       for field in (title, snippet)) for phrase in self.phrases):
                delta += 0.15
                reasons.append("exact phrase")
            else:
                delta -= 0.12
        if self.identifiers:
            visible = set(IDENTIFIER.findall(title + " " + path + " " + url.fragment.lower()))
            # Small English locale tie-break for ASCII API queries.
            if path.startswith("/en/") and all(t.isascii() for t in terms):
                delta += 0.025
            if self.identifiers <= visible:
                delta += 0.13
                reasons.append("exact identifier")
            elif self.identifiers <= set(IDENTIFIER.findall(snippet)):
                delta += 0.07
                reasons.append("identifier in snippet")
            else:
                delta -= 0.16
        if self.direction:
            transitions = DIRECTION.findall(title) or DIRECTION.findall(snippet)
            if self.direction in transitions:
                delta += 0.22
                reasons.append("requested version transition")
            elif transitions:
                delta -= 0.25
                reasons.append("different version transition")
        if self.stable:
            if PREVIEW.search(title) or re.search(r"\bpreview only\b", snippet):
                delta -= 0.35
                reasons.append("preview indicators")
            elif self.latest and publisher_match(url.hostname, terms):
                if (path.strip("/") in {"downloads", "download", "releases", "versions"}
                        and not set(url.hostname.split(".")) & {"test", "preview", "staging"}):
                    delta += 0.32
                    reasons.append("publisher release index")
                elif set(url.hostname.split(".")) & {"discuss", "forum", "test", "pypi"}:
                    delta -= 0.18
        if reasons:
            result.why = ("; ".join(reasons) + "; " + result.why)[:300]
        return delta
