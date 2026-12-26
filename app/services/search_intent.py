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
    "stripe": ("stripe.com",), "redis": ("redis.io",),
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
    terms = words(query)
    extras = [k for k in role_keywords(role) if k not in terms][:3]
    if terms & PUBLISHERS.keys() and terms & {"release", "releases", "changelog"}:
        extras.append("official")
    expanded = " ".join([query, *extras])
    return expanded if len(expanded) <= 400 else query


def publisher_match(host: str, terms: set[str]) -> bool:
    return any(host == domain or host.endswith("." + domain)
               for term in terms for domain in PUBLISHERS.get(term, ()))


def preferred_domains(query: str, role: str | None) -> list[str]:
    terms = words(query)
    publishers = terms & PUBLISHERS.keys()
    if len(publishers) != 1 or terms & {"vs", "alternatives", "reviews", "comparison", "reddit"}:
        return []
    if not role_keywords(role) and not terms & {"release", "releases", "changelog", "official"}:
        return []
    return list(PUBLISHERS[publishers.pop()])
