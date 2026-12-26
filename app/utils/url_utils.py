"""URL normalization shared by retrieval endpoints."""

from urllib.parse import urlsplit, urlunsplit


def canonicalize_url(url: str) -> str:
    """Normalize scheme/host and remove fragments and default ports."""
    parsed = urlsplit(url.strip())
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.port is not None and not (
        (scheme == "http" and parsed.port == 80)
        or (scheme == "https" and parsed.port == 443)
    ):
        host = f"{host}:{parsed.port}"
    if parsed.username or parsed.password:
        raise ValueError("URLs containing credentials are not supported.")
    path = parsed.path or "/"
    return urlunsplit((scheme, host, path, parsed.query, ""))
