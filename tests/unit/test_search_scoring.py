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


def test_domain_authority_is_query_specific():
    from app.services.search_intent import publisher_match

    assert publisher_match("docs.aws.amazon.com", {"aws"})
    assert not publisher_match("docs.aws.amazon.com.example", {"aws"})
    assert not publisher_match("docs.aws.amazon.com", {"python"})


def test_query_expansion_preserves_original_subject():
    from app.services.search_intent import expand_query

    assert expand_query("storage", "security analyst").startswith("storage security")
    assert "pricing" in expand_query("storage", "finance")
    assert expand_query("storage", "unknown") == "storage"
    assert expand_query("storage", None) == "storage"


def test_publisher_beats_unrelated_docs_host():
    def rank(host):
        return candidate(RawSearchResult(f"https://{host}/install", "Docker install"),
                         {"docker", "install"}, set(), date(2026, 1, 31), None)[1]

    assert rank("docs.docker.com") > rank("docs.docker.com.example")


def test_date_normalization_utc():
    from app.services.search_scoring import normalized_date

    today = date(2026, 1, 31)
    assert normalized_date("Sun, 01 Feb 2026 01:00:00 +0200", today) == today
    assert normalized_date("2026-02-01T01:00:00+02:00", today) == today
    assert normalized_date("01/02/2026", today) is None
    assert normalized_date("Sun, 01 Feb 2026 01:00:00 GMT", today) is None


def test_shared_date_parser_for_inspection_metadata():
    from app.utils.dates import parse_iso_date

    assert parse_iso_date("2024-09-30") == "2024-09-30"
    assert parse_iso_date(" 2024-10-01T01:00:00+02:00 ") == "2024-09-30"
    assert parse_iso_date("09/10/2024") is None
    assert parse_iso_date(None) is None
