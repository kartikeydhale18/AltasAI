"""URL canonicalization helpers shared across /find, /inspect, and /open."""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def canonicalize_url(url: str) -> str:
    """Normalize an HTTP(S) URL consistently for caching, deduplication, and lookup.

    Rules:
    - Strip surrounding whitespace.
    - Require http or https scheme with a non-empty hostname.
    - Lowercase scheme and hostname.
    - Drop default ports (:80 for http, :443 for https).
    - Strip URL fragments (#...).
    - Normalize empty path to '/', and strip trailing '/' on non-root paths.
    - Sort query parameters deterministically while preserving blank values.
    """
    raw = url.strip()
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("URL must be a valid http:// or https:// URL.")

    hostname = parts.hostname.lower()
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"

    port = parts.port
    default_port = 80 if scheme == "http" else 443
    if port is not None and port != default_port:
        netloc = f"{hostname}:{port}"
    else:
        netloc = hostname

    path = parts.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/") or "/"

    query = ""
    if parts.query:
        query_items = sorted(parse_qsl(parts.query, keep_blank_values=True))
        query = urlencode(query_items, doseq=True)

    return urlunsplit((scheme, netloc, path, query, ""))
