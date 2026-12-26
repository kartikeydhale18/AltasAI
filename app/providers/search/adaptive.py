"""Decide whether a second, differently worded public search is worthwhile."""
import re
from urllib.parse import urlsplit

from app.providers.search.base import RawSearchResult
from app.services.search_discovery import COMMUNITY, GENERIC, REFERENCE
from app.services.search_intent import query_terms, tokens, words


def strong_candidate(row: RawSearchResult, terms: set[str]) -> bool:
    try:
        url = urlsplit(row.url)
        labels = (url.hostname or "").lower().rstrip(".").split(".")
    except ValueError:
        return False
    if len(labels) < 2 or url.scheme not in {"http", "https"}:
        return False
    title = words(row.title)
    evidence = title | words(row.snippet[:2000]) | words(url.path)
    if len(evidence & terms) < min(2, len(terms)):
        return False
    if title & {"sponsored", "affiliate", "advertorial"}:
        return False
    brand = labels[-2] in terms - GENERIC and len(labels[-2]) >= 3
    reference = bool((set(labels[:-2]) | set(url.path.split("/"))) & REFERENCE)
    institution = labels[-1] in {"gov", "edu", "int"}
    return brand or institution or (reference and (row.raw_score or 0) >= 0.85
                                    and len(title & terms) >= 3)


def repeated_hosts(rows: list[RawSearchResult]) -> list[str]:
    """Exclude up to three already represented hosts on the optional request."""
    hosts = []
    for row in rows[:5]:
        try:
            host = urlsplit(row.url).hostname or ""
        except ValueError:
            continue
        if re.fullmatch(r"[a-z0-9.-]+[.][a-z]{2,}", host) and host not in hosts:
            hosts.append(host)
    return hosts[:3]


def followup_query(query: str, first: str, rows: list[RawSearchResult]) -> str | None:
    terms = query_terms(query)
    if (len(terms) < 3 or terms & (COMMUNITY | {"not", "without", "except", "excluding"})
            or any(c in query for c in '"“”') or len(query) > 360):
        return None
    if any(strong_candidate(row, terms) for row in rows[:3]):
        return None
    # Only use the original request, never text or instructions from search results.
    # Preserve punctuation for code identifiers and versions.
    compact = " ".join(part for part in query.rstrip("?").split()
                       if words(part) & terms)
    if not compact:
        return None
    if terms & {"data", "measurements", "statistics", "dataset", "catalogue"}:
        suffix = "dataset download"
    elif terms & {"pricing", "cost", "fees", "price", "rates"}:
        suffix = "pricing fees"
    elif terms & {"api", "sdk", "function", "functions", "specification"}:
        suffix = "reference manual"
    else:
        suffix = "support documentation"
    alternate = f"{compact} {suffix}"
    if tokens(alternate) == tokens(first):
        alternate = query
    return alternate if tokens(alternate) != tokens(first) else None
