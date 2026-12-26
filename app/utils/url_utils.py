"""URL canonicalization helpers shared across /find, /inspect, and /open (Owner: Member 2/3)."""


def canonicalize_url(url: str) -> str:
    """Normalize a URL consistently before caching, deduplicating, or slice lookup."""
    raise NotImplementedError("canonicalize_url is not implemented yet.")
