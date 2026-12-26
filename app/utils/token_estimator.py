"""Deterministic word-based token estimate helper."""


def estimate_tokens(text: str) -> int:
    """Return a non-negative approximate token count for slice text."""
    words = len(text.split())
    return max(0, int(round(words * 1.3))) if words else 0
