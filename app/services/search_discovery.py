"""Retrieval cues for searches without a publisher filter."""
import re
from urllib.parse import urlsplit

from app.services.search_intent import expand_query, query_terms, words

COMMUNITY = {"reddit", "forums", "forum", "review", "reviews", "alternatives",
             "opinion", "experiences", "examples", "comparison", "vs", "versus"}
REFERENCE = {"help", "support", "docs", "documentation", "manual", "reference",
             "guides", "learn", "developer", "developers"}
GENERIC = REFERENCE | {"www", "cloud", "data", "news", "blog", "api", "web", "app",
                       "server", "online", "tools", "search", "official", "example"}


def discovery_query(query: str, role: str | None) -> str:
    """Keep the subject intact and use role as context rather than extra tasks."""
    terms = words(query)
    if terms & COMMUNITY or '"' in query or '“' in query:
        return query
    # Regional AWS pages can have English search titles. Ask for the default
    # price list only on bare product queries, preserving regional qualifiers.
    if re.fullmatch(r"AWS\s+[a-z0-9-]+\s+pricing", query.strip(), re.I | re.ASCII) and len(query) <= 360:
        return f"{query.strip()} English site:aws.amazon.com official"
    base = expand_query(query, None)
    if "official" in terms:
        return base
    if terms & {"data", "dataset", "measurements", "catalog", "statistics", "catalogue"}:
        hint = "official data"
    elif terms & {"price", "pricing", "fees", "cost", "rates", "charges"}:
        hint = "official"
    elif role in {"engineering", "developer", "engineer"} or terms & {"api", "sdk", "specification"}:
        hint = "official documentation"
    elif terms & {"setup", "settings", "enable", "configure", "install", "account", "how"}:
        hint = "official help"
    elif len(terms) <= 3 and role:
        return expand_query(query, role)
    else:
        hint = "official"
    expanded = f"{base} {hint}"
    return expanded if len(expanded) <= 400 else base


def discovery_score(query, row, result, position: int = 1):
    """Score search relevance separately from the API's trust heuristic."""
    url = urlsplit(result.url)
    terms = query_terms(query)
    title = words(result.title)
    body = words(row.snippet[:2000])
    overlap = terms & (title | body)
    if not overlap or result.trust < 0.35:
        return 0.0
    labels = url.hostname.rstrip(".").split(".")
    # No registrable-domain guess on multi-label suffixes. This is a weak
    # relevance cue only, never proof of ownership or source authority.
    label = labels[-2] if len(labels) >= 2 else ""
    brand = label in terms - GENERIC and len(label) >= 3
    reference = bool((set(labels[:-2]) | set(url.path.lower().split("/"))) & REFERENCE)
    institution = labels[-1] in {"gov", "edu", "int"}
    supported = len(overlap) >= min(2, len(terms))
    score = 0.0
    if row.raw_score is not None:
        # Preserve strong retrieval signals even for terse reference titles.
        # Tail results still compete on lexical, role and metadata evidence.
        score += 0.18 * row.raw_score
        if supported or brand or reference:
            score += 0.36 / (position + 0.5)
    if not supported or terms & COMMUNITY:
        return score
    if brand:
        score += 0.17
    if reference and (brand or terms & title & body):
        score += 0.11
    if institution and terms & title:
        score += 0.09
    return score
