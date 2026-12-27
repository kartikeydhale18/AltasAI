from types import SimpleNamespace

import pytest

from app.config import Settings
from app.services.ranking_service import needs_semantic_ranking


@pytest.mark.parametrize("query,expected", [
    ("Revenue", False),
    ("revenue FY2024", False),
    ("Revenue 2023", True),
    ("How much did customers spend?", True),
    ("annual", True),
    ("", False),
])
def test_routing(query, expected):
    records = [SimpleNamespace(title="Revenue", content="Annual sales 2024"),
               SimpleNamespace(title="Costs", content="Annual expenses 2023")]
    assert needs_semantic_ranking("adaptive", query, records) is expected
    assert not needs_semantic_ranking("bm25", query, records)
    assert needs_semantic_ranking("hybrid", query, records)
    assert not needs_semantic_ranking("adaptive", query, records[:1])


def test_adaptive_without_fastembed(monkeypatch):
    import sys
    from app.services import hybrid

    assert Settings(ranking_mode="adaptive").ranking_mode == "adaptive"
    records = [SimpleNamespace(title=t, content=t) for t in ("one", "two")]
    monkeypatch.setitem(sys.modules, "fastembed", None)
    hybrid._load.cache_clear()
    try:
        assert hybrid.rerank("question", records, None) is records
    finally:
        hybrid._load.cache_clear()
