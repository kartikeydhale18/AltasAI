import asyncio

from scripts.benchmark_find import benchmark, quality


def test_metrics_count_missing_slots_and_ignore_duplicate_hits():
    assert quality([], {"a"})["reciprocal_rank"] == 0
    assert quality(["b", "a", "a"], {"a"}) == {
        "precision_at_5": 0.2, "reciprocal_rank": 0.5, "top_hit": 0,
    }


def test_offline_find_baseline():
    report = asyncio.run(benchmark())
    assert report["summary"]["precision_at_5"] >= 0.95
    assert report["summary"]["mrr"] == 1
    assert report["summary"]["role_accuracy"] == 1
    assert report["repeat"]["urls"] == report["runs"][0]["urls"]
    fresh = next(run for run in report["runs"] if "dated" in run)
    assert fresh["dated"] == fresh["compliant"] == 5
    assert fresh["unknown"] == 1


def test_url_signal_checks_publisher_and_topic():
    from scripts.benchmark_find import url_signal

    case = {"publisher": "example.org", "topics": {"finance": ["pricing"]}}
    assert url_signal(case, "finance", ["https://docs.example.org/pricing"])
    assert not url_signal(case, "finance", ["https://example.org/security?x=pricing"])
    assert not url_signal(case, "finance", ["https://example.org.invalid/pricing"])
