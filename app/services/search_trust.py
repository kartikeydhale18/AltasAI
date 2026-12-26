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
    trust = 0.4 + 0.1 * (url.scheme == "https") + 0.1 * dated
    reasons = []
    if embedded and not publisher:
        trust -= 0.2
        reasons.append("publisher name inside unrelated host")
    elif community:
        reasons.append("community or preview URL")
    elif publisher:
        trust += 0.35
        reasons.append("publisher domain")
    elif path & {"reference", "docs", "documentation", "manual", "guides"}:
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
    if promotional or stuffed:
        trust -= 0.4
    if promotional:
        reasons.append("promotional terms")
    if stuffed:
        reasons.append("repetitive title")
    return SourceSignals(round(max(0, trust), 2), publisher, promotional, tuple(reasons))
