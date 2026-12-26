import pytest
from pydantic import ValidationError

from app.schemas.find import FindRequest, FindResponse, FindResult


def test_find_request_valid_with_supplied_source() -> None:
    req = FindRequest(
        contract="agent-search/1",
        query="Cloudflare Workers paid plan",
        role="security",
        freshness={"max_age_days": 365},
        source={"search_url": "https://example.test/search?q=Cloudflare+Workers"},
    )
    assert req.contract == "agent-search/1"
    assert req.source is not None
    assert req.source.search_url.startswith("https://")


def test_find_request_rejects_bad_contract() -> None:
    with pytest.raises(ValidationError):
        FindRequest(contract="wrong/0", query="test", role=None, freshness=None)


def test_find_response_empty_is_valid() -> None:
    resp = FindResponse(results=[])
    assert resp.results == []


def test_find_response_enforces_constraints() -> None:
    result = FindResult(
        url="https://developers.cloudflare.com/workers/platform/pricing/",
        title="Cloudflare Workers pricing",
        date="2025-01-15",
        trust=0.96,
        why="Official documentation; directly discusses Workers pricing.",
    )
    resp = FindResponse(results=[result])
    assert len(resp.results) == 1

    with pytest.raises(ValidationError):
        FindResult(
            url="https://example.com",
            title="Bad trust",
            date=None,
            trust=1.5,
            why="Invalid score",
        )

    with pytest.raises(ValidationError):
        FindResult(
            url="https://example.com",
            title="Bad date",
            date="15-01-2025",
            trust=0.5,
            why="Invalid date format",
        )
