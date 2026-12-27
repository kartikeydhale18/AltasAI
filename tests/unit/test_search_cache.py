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


def test_cancelled_waiter_does_not_cancel_shared_lookup():
    import asyncio

    async def check():
        cache = SearchCache()
        started, finish = asyncio.Event(), asyncio.Event()
        calls = 0

        async def load():
            nonlocal calls
            calls += 1
            started.set()
            await finish.wait()
            return FindResponse(results=[])

        first = asyncio.create_task(cache.get_or_load(("q",), load, 30))
        await started.wait()
        second = asyncio.create_task(cache.get_or_load(("q",), load, 30))
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)
        finish.set()
        assert (await second).results == []
        assert calls == 1 and not cache.pending
        await cache.get_or_load(("q",), load, 30)
        assert calls == 2  # Empty results remain uncached.

    asyncio.run(check())


def test_failed_lookup_releases_key_for_retry():
    import asyncio

    async def check():
        cache = SearchCache()
        calls = 0

        async def load():
            nonlocal calls
            calls += 1
            raise TimeoutError()

        errors = await asyncio.gather(
            *(cache.get_or_load(("q",), load, 30) for _ in range(8)),
            return_exceptions=True,
        )
        assert all(isinstance(error, TimeoutError) for error in errors)
        assert calls == 1 and not cache.pending
        await asyncio.gather(cache.get_or_load(("q",), load, 30), return_exceptions=True)
        assert calls == 2

    asyncio.run(check())


def test_one_off_scan_preserves_reused_result_until_expiry():
    now = 0
    cache = SearchCache(capacity=4, clock=lambda: now)
    value = FindResponse(results=[FindResult(
        title="Guide", url="https://example.org", trust=0.5, date=None, why="Match"
    )])
    cache.put(("hot",), value, 5)
    assert cache.get(("hot",)) == value
    for i in range(50):
        cache.put((i,), value, 60)
    assert len(cache.entries) == 4
    assert cache.get(("hot",)) == value
    now = 6
    cache.put(("new",), value, 60)
    assert ("hot",) not in cache.entries and ("hot",) not in cache.protected
    assert cache.get((49,)) == value
