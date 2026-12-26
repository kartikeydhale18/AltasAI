"""Search metadata heuristics. No extra page requests or claim verification."""
import re
from dataclasses import dataclass

from app.services.search_intent import PUBLISHERS, publisher_match, words


@dataclass(frozen=True)
class SourceSignals:
    trust: float
    publisher: bool
    promotional: bool
    reasons: tuple[str, ...]


NEGATED_DISCLOSURE = re.compile(
    r"\b(?:no|without|does not contain|do not use) (?:any )?affiliate links?\b"
    r"|\bnot sponsored\b|\b(?:do not|don.t|never) (?:earn|receive) "
    r"(?:a |any )?(?:commissions?|compensation)\b", re.I
)
DISCLOSURE = re.compile(
    r"\b(?:earn(?:s)? (?:an? )?(?:affiliate )?commission|affiliate links?|"
    r"sponsored (?:by|post|content)|paid partnership|receive compensation|earn commissions)\b", re.I
)

# These are weak metadata signals, not verification of a page's contents.
PRIMARY_PATH = {"reference", "docs", "documentation", "manual", "guides"}
COMMENTARY_PATH = {"blog", "blogs", "opinion", "reviews", "review", "news"}
AGGREGATOR_PATH = {"tag", "tags", "category", "categories", "search", "results"}
ATTRIBUTION = re.compile(r"\b(?:written by|authored by|by dr\.|peer[- ]reviewed|"
                         r"published by|maintained by)\s+\w+", re.I)
REFERENCES = re.compile(r"\b(?:references|bibliography|source data|research paper|"
                        r"technical report|doi:)\b", re.I)


def assess_source(url, terms: set[str], title: str, snippet: str,
                  dated: bool, stuffed: bool) -> SourceSignals:
    host = url.hostname.rstrip(".")
    labels = set(host.split("."))
    path = set(url.path.casefold().strip("/").split("/"))
    sections = labels | path
    community = bool(sections & {"forum", "forums", "community", "discuss", "preview"})
    publisher = publisher_match(host, terms) and not community
    embedded = any(
        f".{domain}." in f".{host}"
        for term in terms for domain in PUBLISHERS.get(term, ())
    )
    body = NEGATED_DISCLOSURE.sub(" ", title + " " + snippet[:2000])
    promotional = bool(DISCLOSURE.search(body) or
                       (words(body) - terms) & {"affiliate", "sponsored", "advertorial", "coupon"})
    trust = 0.4 + 0.1 * (url.scheme == "https") + 0.04 * dated
    reasons = []
    if url.scheme == "https":
        reasons.append("HTTPS")
    if dated:
        reasons.append("dated result")
    if embedded and not publisher:
        trust -= 0.2
        reasons.append("publisher name inside unrelated host")
    elif community:
        reasons.append("community or preview URL")
    elif publisher:
        trust += 0.35
        reasons.append("publisher domain")
    elif path & PRIMARY_PATH:
        # Weak corroboration for unfamiliar sites. A host prefix alone earns nothing.
        overlap = terms & words(title) & words(snippet[:2000])
        if len(overlap) >= 2:
            trust += 0.06
            reasons.append("reference path and matching snippet terms")
            # A label match is weak evidence, never a verified publisher identity.
            generic = {"docs", "developer", "developers", "cloud", "storage", "service",
                       "guide", "guides", "manual", "reference", "example", "support"}
            project = (overlap & set(host.split(".")[:-1])) - generic
            if not promotional and not stuffed and any(len(t) >= 4 for t in project):
                trust += 0.08
                reasons.append("query term matches host label")
    # Distinguish the type of the specific result from the domain's identity.
    # Require corroborating text for positive signals and cap each contribution.
    overlap = terms & words(title) & words(snippet[:2000])
    if overlap and snippet.strip() and not community:
        coverage = len(overlap) / max(1, len(terms))
        trust += 0.04 * coverage
        reasons.append("title and snippet corroboration")
    if len(overlap) >= 2 and not community:
        if ATTRIBUTION.search(snippet[:2000]):
            trust += 0.04
            reasons.append("attribution in snippet")
        if REFERENCES.search(snippet[:2000]):
            trust += 0.04
            reasons.append("references in snippet")
    if sections & COMMENTARY_PATH:
        trust -= 0.07
        reasons.append("commentary or review URL")
    if path & AGGREGATOR_PATH:
        trust -= 0.10
        reasons.append("listing or search URL")
    if url.path.strip("/") == "":
        trust -= 0.05
        reasons.append("homepage rather than a specific page")
    if promotional or stuffed:
        trust -= 0.4
    if promotional:
        reasons.append("promotional terms")
    if stuffed:
        reasons.append("repetitive title")
    return SourceSignals(round(min(1, max(0, trust)), 2), publisher, promotional, tuple(reasons))
