"""Additional cases beyond the original 16 challenge pairs."""
import asyncio

import pytest

from app.providers.search.base import RawSearchResult
from scripts.benchmark_find_challenge import cases, count_wins


@pytest.mark.parametrize("label,query,rows,options", cases(), ids=[c[0] for c in cases()])
def test_challenge(label, query, rows, options):
    assert asyncio.run(count_wins(query, rows, options)) == 2


@pytest.mark.parametrize("query,right,wrong", [
    ("Rust migration 1.72 → 1.76", "Rust migration 1.72 to 1.76", "Rust migration 1.76 to 1.72"),
    ("Python os.path get_file_size", "Python os.path get_file_size", "Python os.path get_size_file"),
    ('API “rate limit”', "API rate limit", "API limit rate"),
    ("Ruby stable release", "Ruby release 3.2.0", "Ruby stable release 3.3.0rc1"),
    ("Ruby beta release", "Ruby beta release", "Ruby stable release"),
    ("Database drivers", "Database drivers without affiliate links",
     "Database drivers with affiliate links"),
    ("Database drivers", "Database drivers independent analysis",
     "Database drivers no affiliate links but sponsored by vendor"),
])
def test_additional_pairs(query, right, wrong):
    rows = [RawSearchResult("https://guide.example/a", right),
            RawSearchResult("https://guide.example/b", wrong)]
    assert asyncio.run(count_wins(query, rows, {})) == 2


def test_freshness_does_not_promote_topic_only_match():
    from datetime import datetime, timezone
    from app.schemas.find import FreshnessFilter

    rows = [RawSearchResult("https://example.com/guide", "AWS Lambda pricing"),
            RawSearchResult("https://example.com/news", "AWS newsletters",
                            date=datetime.now(timezone.utc).date().isoformat())]
    options = {"freshness": FreshnessFilter(max_age_days=30)}
    assert asyncio.run(count_wins("AWS Lambda pricing", rows, options)) == 2
