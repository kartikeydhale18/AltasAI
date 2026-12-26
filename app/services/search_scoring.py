import ipaddress
import re
from datetime import date, datetime
from urllib.parse import parse_qsl, urlsplit

from app.config import get_settings
from app.providers.search.base import RawSearchResult
from app.providers.search.common import public_ip
from app.schemas.find import FindResult

from app.services.search_intent import publisher_match, words


def normalized_date(value: str | None, today: date) -> date | None:
    try:
        parsed = datetime.fromisoformat(value or "").date()
        return parsed if parsed <= today else None
    except ValueError:
        return None


def candidate(row: RawSearchResult, terms: set[str], role_terms: set[str],
              today: date, max_age: int | None):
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

    stamp = normalized_date(row.date, today)
    age = (today - stamp).days if stamp else None
    if age is not None and max_age is not None and age > max_age:
        return None

    title = " ".join(row.title.split())[:240] or host
    heading = words(title + " " + host + url.path)
    text = heading | words(row.snippet[:2000])
    matches = sorted(terms & text)
    if not matches:
        return None
    relevance = (0.75 * len(matches) + 0.25 * len(terms & heading)) / len(terms)
    # Give partial credit to billing language without claiming an exact match.
    pricing_related = ("pricing" in terms and "pricing" not in text
                       and bool(heading & {"billing", "rates", "costs", "prices"}))
    if pricing_related:
        relevance += 0.65 / len(terms)
    role_hits = sorted(role_terms & text)
    role_score = min(1, 0.8 * len(role_terms & heading) + 0.2 * len(role_hits))
    if role_terms and not role_hits:
        relevance *= 0.8
    fresh = 0.35 if age is None else 1 / (1 + age / 365)
    docs = host.startswith(("docs.", "developer.", "developers.")) or "/docs/" in url.path
    promo = bool(text & {"affiliate", "sponsored", "advertorial", "coupon"})
    publisher = publisher_match(host, terms)
    community = host.split(".")[0] in {"forum", "forums", "community", "discuss"}
    trust = 0.4 + 0.1 * (url.scheme == "https") + 0.1 * bool(stamp)
    if publisher and not community:
        trust += 0.35
    elif docs:
        trust += 0.08
    if promo:
        trust = max(0, trust - 0.4)
        relevance *= 0.65
    if url.path.rstrip("/").endswith("/search") or host.startswith("legacy."):
        relevance *= 0.4
    cfg = get_settings()
    score = (cfg.weight_relevance * relevance + cfg.weight_trust * trust
             + cfg.weight_freshness * fresh + cfg.weight_role * role_score)
    reasons = ["Matches " + ", ".join(matches[:5])]
    if pricing_related:
        reasons.append("related pricing terms")
    if role_hits:
        reasons.append("role terms " + ", ".join(role_hits[:3]))
    if publisher and not community:
        reasons.append("publisher domain")
    if docs:
        reasons.append("documentation URL")
    if promo:
        reasons.append("promotional terms")
    reasons.append(stamp.isoformat() if stamp else "date unknown")
    result = FindResult(url=row.url, title=title, trust=round(trust, 2),
                        date=stamp.isoformat() if stamp else None, why="; ".join(reasons)[:300])
    # Only canonicalize the comparison key. Preserve the original URL for /inspect.
    params = tuple(sorted((k, v) for k, v in parse_qsl(url.query, keep_blank_values=True)
                          if not k.lower().startswith("utm_") and k not in {"gclid", "fbclid"}))
    key = (url.scheme, host, url.port or (443 if url.scheme == "https" else 80),
           url.path.rstrip("/"), params)
    return key, score, result
