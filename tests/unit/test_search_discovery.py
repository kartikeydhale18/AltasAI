import pytest

from app.providers.search.base import RawSearchResult
from app.providers.search.common import parse_results
from app.schemas.find import FindResult
from app.services.search_discovery import discovery_query, discovery_score


@pytest.mark.parametrize("value", [-1, 1.2, float("nan"), float("inf"), True, "0.5", None])
def test_reject_invalid_provider_score(value):
    row = {"url": "https://example.org", "score": value}
    assert parse_results([row], provider_scores=True)[0].raw_score is None


def test_supplied_results_cannot_set_provider_ranking():
    row = {"url": "https://example.org", "score": 0.97}
    assert parse_results([row])[0].raw_score is None
    assert parse_results([row], provider_scores=True)[0].raw_score == 0.97


@pytest.mark.parametrize("query", ["Cloud storage reviews", "Tool A vs Tool B",
                                   'How to use "foo bar"', "Forum examples of widgets"])
def test_preserve_explicit_intent(query):
    assert discovery_query(query, "engineering") == query


def test_role_does_not_change_specific_task():
    query = "How can I configure widget scaling?"
    expanded = discovery_query(query, "engineering")
    assert expanded.startswith(query)
    assert "sdk" not in expanded and "architecture" not in expanded


def test_host_signal_needs_evidence_and_does_not_change_trust():
    def score(host, snippet="Quill sync", title="Quill sync", trust=0.5):
        url = f"https://{host}/page"
        row = RawSearchResult(url, title, snippet, raw_score=0.6)
        result = FindResult(url=url, title=title, trust=trust, date=None, why="query match")
        value = discovery_score("Quill sync", row, result)
        assert result.trust == trust
        return value

    assert score("docs.quill.example") > score("quill.example") > score("quill.example.invalid")
    assert score("docs.quill.example", "", "Unrelated") == 0
    assert score("docs.quill.example", trust=0.1) == 0


def test_provider_order_counts_only_for_supported_results():
    def score(position, title):
        url = "https://library.example/manual"
        row = RawSearchResult(url, title, raw_score=0.87)
        result = FindResult(url=url, title=title, trust=0.55, date=None, why="Match")
        return discovery_score("Quill databases", row, result, position)

    assert score(1, "Quill databases") > score(12, "Quill databases")
    assert score(1, "Other subject") == 0
