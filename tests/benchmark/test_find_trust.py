from datetime import date

import pytest

from app.providers.search.base import RawSearchResult
from app.services.search_intent import words
from app.services.search_scoring import candidate


def assess(url, query="Widget API", snippet="", title=None):
    row = RawSearchResult("https://" + url, title or query, snippet)
    return candidate(row, words(query), set(), date(2026, 1, 1), None)[2]


def test_docs_prefix_alone_is_not_authority():
    assert assess("docs.example.org/a").trust == assess("example.org/a").trust


def test_independent_reference_has_explainable_support():
    guide = assess("project.example/reference/widget-api", snippet="Widget API returns JSON.")
    assert guide.trust > assess("docs.example.org/a").trust
    assert "snippet" in guide.why


def test_nested_publisher_name_is_not_an_endorsement():
    fake = assess("docs.python.org.example/install", "Python install")
    assert fake.trust < assess("independent.example/install", "Python install").trust
    assert "publisher domain" not in fake.why


@pytest.mark.parametrize("url", ["forum.python.org/a", "www.python.org/community/a",
                                 "docs.preview.python.org/a"])
def test_community_or_preview_is_distinct_from_publisher_docs(url):
    result = assess(url, "Python install")
    assert result.trust < assess("docs.python.org/a", "Python install").trust
    assert "publisher domain" not in result.why


@pytest.mark.parametrize("query", ["Stripe coupon API", "Affiliate tracking API"])
def test_promotional_words_can_be_the_subject(query):
    result = assess("project.example/docs/api", query)
    assert "promotional" not in result.why
    assert result.trust >= 0.5


def test_disclosure_still_matters_on_topic():
    query = "Coupon API"
    guide = assess("project.example/docs/api", query)
    paid = assess("project.example/docs/api", query, "We earn a commission on purchases.")
    assert paid.trust < guide.trust
