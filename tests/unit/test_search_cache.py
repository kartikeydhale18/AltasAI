from app.schemas.find import FindResponse, FindResult
from app.services.search_cache import SearchCache


def test_expiry_eviction_and_copy_isolation():
    now = 0
    cache = SearchCache(capacity=2, clock=lambda: now)
    response = FindResponse(results=[FindResult(
        title="Title", url="https://example.org", trust=0.5, date=None, why="Match"
    )])
    cache.put(("empty",), FindResponse(results=[]), 5)
    assert cache.get(("empty",)) is None
    for name in ("a", "b"):
        cache.put((name,), response, 5)
    cache.get(("a",)).results.clear()
    cache.put(("c",), response, 5)
    assert cache.get(("b",)) is None
    assert cache.get(("a",)) == response
    now = 5
    assert cache.get(("a",)) is None
