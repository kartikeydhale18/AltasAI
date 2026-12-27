"""Deterministic estimates shared by slice splitting and API responses."""


def word_units(text: str) -> int:
    """Count ordinary words, charging long unbroken runs by UTF-8 size."""
    return sum(1 if len(word) <= 16 else (len(word.encode("utf-8")) + 3) // 4
               for word in text.split())


def estimate_tokens(text: str) -> int:
    return round(word_units(text) * 1.3)
