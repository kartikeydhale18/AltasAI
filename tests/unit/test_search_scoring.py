from datetime import date

from app.providers.search.base import RawSearchResult
from app.services.search_scoring import candidate


def score(path, stamp):
    row = RawSearchResult("https://example.org/" + path, "Widgets", date=stamp)
    return candidate(row, {"widgets"}, set(), date(2026, 1, 31), 30)


def test_age_boundary_and_missing_dates():
    assert score("a", "2025-12-31") is None
    assert score("a", "2026-01-01")[1] < score("a", "2026-01-31")[1]
    for stamp in (None, "yesterday", "2028-01-01"):
        assert score("a", stamp)[2].date is None


def test_normalization_preserves_query_identity():
    original = score("a?version=2", None)
    duplicate = score("a/?utm_campaign=ad&version=2#section", None)
    assert original[0] == duplicate[0]
    assert original[0] != score("a?version=3", None)[0]
    assert duplicate[2].url.endswith("#section")
