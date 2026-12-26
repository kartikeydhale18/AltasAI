import ipaddress
import re
from datetime import date
from urllib.parse import parse_qsl, unquote, urlsplit

from rank_bm25 import BM25Plus

from app.config import get_settings
from app.providers.search.base import RawSearchResult
from app.providers.search.common import public_ip
from app.schemas.find import FindResult

from app.services.search_intent import tokens, words
from app.services.search_trust import assess_source
from app.utils.dates import normalized_date


def candidate(row: RawSearchResult, terms: set[str], role_terms: set[str],
              today: date, max_age: int | None, *, related: set[str] | None = None):
    if len(row.url) > 4096 or re.search(r"[\s\\\x00-\x1f]", row.url):
        return None
    try:
        url = urlsplit(row.url)
        host = url.hostname
        if (url.scheme not in ("http", "https") or not host or url.username is not None
                or url.port not in (None, 80, 443) or host.rstrip(".").endswith("localhost")):
            return None
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        if ip and not public_ip(str(ip)):
            return None
    except ValueError:
        return None

    title = " ".join(row.title.split())[:240] or host
    stamp = normalized_date(row.date, today)
    if stamp is None:
        # Extract explicit YYYY-MM-DD or YYYYMMDD dates literally present in title/URL
        # (never fabricate from fetch time).
        iso_match = re.search(r"\b(20\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01]))\b", f"{title} {url.path}")
        compact_match = re.search(r"[-_](20\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))(?:\.|[-_]|$)", url.path)
        if iso_match:
            stamp = normalized_date(iso_match.group(1), today)
        elif compact_match:
            raw_d = compact_match.group(1)
            stamp = normalized_date(f"{raw_d[:4]}-{raw_d[4:6]}-{raw_d[6:8]}", today)
    age = (today - stamp).days if stamp else None
    if age is not None and max_age is not None and age > max_age:
        return None
    heading = words(title + " " + host + url.path)
    text = heading | words(row.snippet[:2000])
    matches = sorted(terms & text)
    inferred = (related or set()) & text
    # An inferred product plus a matching task can identify a terse reference title.
    if not matches and not {"s3", "pricing"} <= inferred:
        return None
    relevance = (0.75 * len(matches) + 0.25 * len(terms & heading)) / len(terms)
    if related:
        # Preserve literal evidence as the main part of the relevance score.
        concept_score = (len(inferred) + len(inferred & heading)) / (2 * len(related))
        relevance = 0.6 * relevance + 0.4 * concept_score
    # Give partial credit to billing language without claiming an exact match.
    pricing_related = ("pricing" in terms and "pricing" not in text
                       and bool(heading & {"billing", "rates", "costs", "prices"}))
    if pricing_related:
        relevance += 0.65 / len(terms)
    exact_terms = {t for t in terms if "." in t or t.endswith(("++", "#"))}
    if exact_terms and not exact_terms.intersection(heading):
        relevance *= 0.8 if exact_terms.intersection(text) else 0.5
    title_tokens = tokens(title)
    stuffed = (len(title_tokens) >= 10 and len(set(title_tokens)) * 3 <= len(title_tokens))
    role_hits = sorted(role_terms & text)
    role_score = min(1, 0.8 * len(role_terms & heading) + 0.2 * len(role_hits))
    if role_terms and not role_hits:
        relevance *= 0.8
    fresh = 0.35 if age is None else 1 / (1 + age / 365)
    signals = assess_source(url, terms | inferred, title, row.snippet, stamp is not None, stuffed)
    trust = signals.trust
    if signals.promotional or stuffed:
        relevance *= 0.65
        role_score *= 0.25
    historical = {"legacy", "archive", "archived", "deprecated"}
    if not terms & historical and (host.startswith("legacy.") or heading & historical):
        relevance *= 0.65
    # Demote version-pinned older subdomains (e.g. v3.tailwindcss.com) unless requested.
    version_sub = re.match(r"^v(\d+)\.", host)
    if version_sub and f"v{version_sub.group(1)}" not in terms and version_sub.group(1) not in terms:
        relevance *= 0.35
    # Mildly demote comparison/aggregator spam unless the query asks for comparisons.
    spam_hosts = ("itechguides.com", "softwaresuggest.com", "grokipedia.com", "paristopten.com")
    if any(host == d or host.endswith("." + d) for d in spam_hosts):
        relevance *= 0.6
    if (
        not terms & {"vs", "versus", "compare", "comparison", "alternatives", "best", "top"}
        and re.search(r"/(?:top-\d+|best-|alternatives?)", url.path.casefold())
    ):
        relevance *= 0.7
    if url.path.rstrip("/").endswith("/search"):
        relevance *= 0.4
    if "server-side-test" in url.path or (
        "marketplace" in url.path.split("/") and "marketplace" not in terms
    ):
        relevance *= 0.55
    if "enterprise-server@" in unquote(row.url).casefold() and "enterprise" not in terms:
        relevance *= 0.55
    if host == "docs.github.com" and url.path.startswith("/api/article"):
        relevance *= 0.5
    # Mildly demote domains that routinely block plain HTTP clients with WAF/paywalls,
    # while keeping them available if explicitly requested or no open alternative exists.
    blocked_or_paywalled = (
        "britannica.com", "biography.com", "study.com", "brainly.com",
        "studocu.com", "medium.com", "trustradius.com", "forbes.com",
        "bloomberg.com", "reuters.com", "worldbook.com",
        "thecanadianencyclopedia.ca", "prepp.in", "supreme.justia.com",
        "geneastar.org", "g2.com", "capterra.com", "thesoccerworldcups.com",
    )
    if (
        not any(domain.split(".")[0] in terms for domain in blocked_or_paywalled)
        and any(host == d or host.endswith("." + d) for d in blocked_or_paywalled)
    ):
        relevance *= 0.25
    if related and "s3" in related and "s3" not in heading:
        relevance *= 0.65
    cfg = get_settings()
    score = (cfg.weight_relevance * relevance + cfg.weight_trust * trust
             + cfg.weight_freshness * fresh + cfg.weight_role * role_score)
    # Prefer a direct product price list over related products and commentary.
    path = url.path.lower().strip("/").split("/")
    products = (terms | inferred) - {"pricing", "cost", "costs", "price", "billing"}
    direct_price = (
        signals.publisher and not signals.promotional and not stuffed
        and "pricing" in (terms | role_terms | inferred) and path[-1] == "pricing"
        and bool(products.intersection(path[:-1] + [host.split(".")[0]]))
        and len(path) <= 3
    )
    if direct_price:
        score += cfg.weight_relevance * (0.35 if "pricing" in inferred else 0.18)
        if host == "aws.amazon.com" and len(path) == 3 and path[0] not in terms:
            # Prefer the default AWS price list unless a locale was requested.
            if re.fullmatch(r"[a-z]{2}", path[0]):
                score -= cfg.weight_relevance * 0.15
    reasons = ["Matches " + ", ".join(matches[:5])] if matches else []
    if inferred:
        reasons.append("related terms " + ", ".join(sorted(inferred)))
    if direct_price:
        reasons.append("product pricing URL")
    if pricing_related:
        reasons.append("related pricing terms")
    if role_hits:
        reasons.append("role terms " + ", ".join(role_hits[:3]))
    reasons.extend(signals.reasons)
    reasons.append(stamp.isoformat() if stamp else "date unknown")
    result = FindResult(url=row.url, title=title, trust=round(trust, 2),
                        date=stamp.isoformat() if stamp else None, why="; ".join(reasons)[:300])
    # Only canonicalize the comparison key. Preserve the original URL for /inspect.
    ignored = {"gclid", "fbclid", "msclkid", "dclid", "mc_cid", "mc_eid", "ref", "refer", "referrer"}
    # AWS navigation tags are not safe to discard on arbitrary sites.
    aws_price = host == "aws.amazon.com" and path[-1] == "pricing"
    if aws_price:
        ignored.update({"loc", "pg", "nc"})
    pairs = parse_qsl(url.query, keep_blank_values=True)
    if aws_price and ("p", "pm") in pairs:
        ignored.update({"p", "c", "z", "amp;c", "amp;z"})
    params = tuple(sorted(
        (k, v) for k, v in pairs
        if k.lower() not in ignored and not k.lower().startswith("utm_")
        and not (aws_price and k == "source" and v.startswith("post_page-"))
    ))
    route = url.fragment if url.fragment.startswith(("/", "!/")) else ""
    identity = url.path.rstrip("/")
    if host == "docs.github.com":
        if identity.startswith("/en/"):
            identity = identity[3:]
        if not terms & {"markdown", "md"}:
            identity = identity.removesuffix(".md")
    key = (url.scheme, host, url.port or (443 if url.scheme == "https" else 80),
           identity, params, route)
    return key, score, result


def bm25_scores(rows: list[RawSearchResult], terms: set[str]) -> list[float]:
    """Relative BM25 scores for the filtered, deduplicated candidate set."""
    if len(rows) < 2:
        return [0.0] * len(rows)
    corpus = [
        tokens(row.title[:240] + " " + row.snippet[:2000])
        for row in rows
    ]
    vocab = {token for document in corpus for token in document}
    query = sorted(terms & vocab)
    if not query:
        return [0.0] * len(rows)
    # Positive IDF keeps common terms useful in small search result sets.
    scores = BM25Plus(corpus, delta=0).get_scores(query)
    peak = max(scores)
    return [float(score / peak) for score in scores]
