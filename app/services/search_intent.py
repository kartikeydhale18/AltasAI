import re

ROLES = {
    "security": "security encryption permissions iam isolation compliance vulnerabilities",
    "engineering": "api sdk architecture performance limits integration engineering",
    "finance": "pricing costs billing price quotas finance cost",
    "sales": "features pricing comparison customers plans sales",
}
ALIASES = {"developer": "engineering", "engineer": "engineering", "financial": "finance"}
# Exact publisher domains, scoped to the query. Avoid rewarding arbitrary 'docs' hosts.
PUBLISHERS = {
    "aws": ("aws.amazon.com",), "cloudflare": ("cloudflare.com",),
    "python": ("python.org",), "react": ("react.dev",),
    "azure": ("azure.microsoft.com", "learn.microsoft.com"),
    "kubernetes": ("kubernetes.io",), "postgresql": ("postgresql.org",),
    "docker": ("docker.com",), "github": ("docs.github.com",),
    "stripe": ("stripe.com",), "redis": ("redis.io",), "git": ("git-scm.com",),
}


# Preserve language punctuation and dotted version boundaries in both rankers.
TOKEN = re.compile(r"[^\W_]+(?:\+\+|#)|v?\d+(?:\.\d+)+|[^\W_]+")


def tokens(value: str) -> list[str]:
    return TOKEN.findall(value.casefold())


def words(value: str) -> set[str]:
    result = set(tokens(value))
    # A request for 3.11 also matches patch releases such as 3.11.8.
    for token in tuple(result):
        if "." in token:
            parts = token.removeprefix("v").split(".")
            result.remove(token)
            result.update(".".join(parts[:n]) for n in range(2, len(parts) + 1))
    return result


def role_keywords(role: str | None) -> list[str]:
    keywords = []
    for token in sorted(words(role or "")):
        name = ALIASES.get(token, token)
        keywords.extend(ROLES.get(name, "").split())
    return list(dict.fromkeys(keywords))


def expand_query(query: str, role: str | None) -> str:
    original = query
    terms = words(query)
    extras = [k for k in role_keywords(role) if k not in terms][:3]
    if terms & PUBLISHERS.keys() and terms & {"release", "releases", "changelog"}:
        extras.append("official")
    related = related_terms(query)
    if related:
        # Compress only plain questions. Preserve quantities, identifiers and negations.
        keep = query_terms(query) - {"many", "much", "make", "will"}
        if "s3" in related:
            keep -= {"store", "files", "cost"}
        if "limits" in related:
            keep.discard("calls")
        if "terabyte" in keep:
            keep.remove("terabyte")
            related.append("TB")
        if not re.search(r"[.:/+#_]", query) and not terms & {"not", "without", "except", "no"}:
            query = " ".join(t for t in tokens(query) if t in keep)
    expanded = " ".join([query, *dict.fromkeys(related + extras)]).strip()
    return expanded if len(expanded) <= 400 else original


def publisher_match(host: str, terms: set[str]) -> bool:
    return any(host == domain or host.endswith("." + domain)
               for term in terms for domain in PUBLISHERS.get(term, ()))


def preferred_domains(query: str, role: str | None) -> list[str]:
    targets = primary_sources(query)
    if targets:
        return list(targets)
    terms = words(query)
    related = set(related_terms(query))
    terms.update(related)
    publishers = terms & PUBLISHERS.keys()
    if len(publishers) != 1 or terms & {"vs", "alternatives", "reviews", "comparison", "reddit"}:
        return []
    if not related and not role_keywords(role) and not terms & {"release", "releases", "changelog", "official"}:
        return []
    return list(PUBLISHERS[publishers.pop()])


QUESTION = re.compile(r"^\s*(?:how|what|when|where|why|which|can|could|do|does|is)\b", re.I)
FILLER = set("how what when where why which can could do does did will would should is are "
             "a an the i me my we our you your it to of on in with for by from".split())


def query_terms(query: str) -> set[str]:
    """Keep literal and code queries intact, including negation and version numbers."""
    terms = words(query)
    if QUESTION.search(query) and not any(c in query for c in '"“”'):
        return terms - FILLER or terms
    return terms


def related_terms(query: str) -> list[str]:
    """Small, context-dependent vocabulary for common developer questions."""
    if not QUESTION.search(query) or any(c in query for c in '"“”'):
        return []
    text = query.casefold()
    terms = words(text)
    if terms & {"without", "not", "except", "excluding", "no"}:
        return []
    extra = []
    if terms & {"cost", "costs", "pay", "price", "charges", "fees"}:
        extra.append("pricing")
    if (terms & {"amazon", "aws"} and terms & {"store", "storage", "storing"}
            and terms & {"files", "objects", "buckets", "object"}
            and not terms & {"photos", "drive", "efs", "ebs", "glacier", "retail", "seller"}):
        extra.extend(["aws", "s3", "storage"])
    if ("api" in terms and terms & {"calls", "requests"}
            and ("how many" in text or "per" in terms)):
        extra.extend(["rate", "limits"])
    if terms & {"cloud", "network", "bandwidth"} and terms & {"data", "traffic"} and (
            "out of" in text or "outbound" in terms):
        extra.append("egress")
    if "git" in terms and terms & {"commit", "commits"} and "undo" in terms:
        extra.extend(["revert", "reset"])
    if "deleted" in terms and ("get back" in text or "recover" in terms):
        extra.append("restore")
    return [word for word in extra if word not in terms]


def primary_sources(query: str) -> tuple[str, ...]:
    """Restrict explicit document requests to appropriate publisher collections."""
    if re.search(r"\b10[ -]?k\b", query, re.I) and re.search(
            r"\b(?:form|filing|assets?|balance|income|inventory|inventories|sec|fiscal|revenue|equipment|cash)\b|\b(?:FY)?20\d\d", query, re.I):
        return ("sec.gov",)
    if re.search(r"\bRFC\s*\d+\b|\bHTTP(?:/\d)?\b.*\b(?:caching|specification|frame.size|proxy.transformed)\b", query, re.I):
        return ("rfc-editor.org", "ietf.org")
    if re.search(r"\bPEP[ -]?\d+\b", query, re.I):
        return ("peps.python.org", "docs.python.org")
    if re.search(r"\bIANA\b", query, re.I):
        return ("iana.org",)
    if re.search(r"\b[a-z]+ v\. [a-z]+", query, re.I):
        return ("law.justia.com", "courtlistener.com", "supremecourt.gov", "law.cornell.edu")
    return ()


def document_links(query: str):
    """Resolve explicit standard IDs, even when general search is unavailable."""
    from app.providers.search.base import RawSearchResult

    for kind, number in re.findall(r"\b(RFC|PEP)[ -]?(\d{1,5})\b", query.upper())[:5]:
        n = int(number)
        if n:
            url = (f"https://www.rfc-editor.org/rfc/rfc{n}.html" if kind == "RFC"
                   else f"https://peps.python.org/pep-{n:04d}/")
            yield RawSearchResult(url, f"{kind} {n}", source_name="Document identifier")
