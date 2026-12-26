"""Development examples, distinct from the blind evaluation set."""
import asyncio

import pytest

from app.providers.search.base import RawSearchResult as Row
from app.services.search_intent import expand_query
from scripts.benchmark_find_challenge import count_wins


@pytest.mark.parametrize("query,answer,distractor", [
    ("How much will it cost to store a terabyte of files on Amazon?",
     "Amazon S3 storage pricing", "How much will it cost to sell on Amazon?"),
    ("How many API calls can I make per minute with Acme?",
     "Acme API rate limits", "How to make API calls with Acme"),
    ("What do I pay to move data out of the cloud?",
     "Cloud network egress pricing", "How to move data to the cloud"),
    ("How do I undo the last commit in Git?",
     "Git revert commit", "How do I create the last commit in Git?"),
    ("How can I stop a running Docker container?",
     "Docker stop container", "How can I list a running Docker container?"),
    ("How do I get back deleted files in Vault?",
     "Vault restore deleted files", "How do I upload files in Vault?"),
])
def test_paraphrase(query, answer, distractor):
    rows = [Row("https://example.org/a", answer), Row("https://example.org/b", distractor)]
    assert asyncio.run(count_wins(query, rows, {})) == 2


@pytest.mark.parametrize("query", [
    "Amazon store returns policy", "Amazon Photos storage pricing",
    "How much is a terabyte hard drive on Amazon?", "AWS EFS storage cost",
    "What is the Amazon rainforest?",
])
def test_no_unrelated_product_assumption(query):
    assert "s3" not in expand_query(query, None).lower()


@pytest.mark.parametrize("project", ["quartzdb", "riverkit"])
def test_unlisted_project_reference(project):
    title = f"{project} sync API"
    snippet = f"{project} sync API returns a job id"
    rows = [Row(f"https://docs.{project}.example/reference/sync", title, snippet),
            Row("https://reviews.example/reference/sync", title, snippet)]
    assert asyncio.run(count_wins(title, rows, {})) == 2


def test_preserve_literal_constraints():
    for query in ('How do I undo a Git commit without reset?', 'How much memory do I need?',
                  'What is the "storage cost" for Amazon files?'):
        assert expand_query(query, None) == query


def test_edition_preference_switches_with_query():
    base = "https://docs.github.com/"
    title = "GitHub REST API rate limits"
    general = Row(base + "rest/rate-limits", title)
    enterprise = Row(base + "enterprise-server@3.9/rest/rate-limits", title + " Enterprise Server")
    assert asyncio.run(count_wins("GitHub REST API rate limits", [general, enterprise], {})) == 2
    assert asyncio.run(count_wins("GitHub Enterprise Server API rate limits",
                                  [enterprise, general], {})) == 2


def test_vendor_aliases_preserve_product_options_and_locales():
    from datetime import date
    from app.services.search_scoring import candidate

    def key(url):
        return candidate(Row("https://" + url, "Pricing"), {"pricing"}, set(), date.today(), None)[0]

    aws = "aws.amazon.com/s3/pricing"
    assert key(aws + "?p=pm&amp%3Bc=s3&amp%3Bz=4") == key(aws + "?p=pm&c=s3g&z=4")
    assert key(aws) != key(aws + "?p=pm&region=us")
    assert key("docs.github.com/en/rest/limits.md") == key("docs.github.com/rest/limits")
    assert key("docs.github.com/fr/rest/limits") != key("docs.github.com/rest/limits")
