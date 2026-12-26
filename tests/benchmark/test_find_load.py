import asyncio

from scripts.benchmark_find_load import scenario


def test_parallel_find_call_counts():
    async def check():
        for distinct, warm, expected in [(1, False, 1), (1, True, 0), (3, False, 3), (8, False, 8)]:
            report = await scenario("test", distinct, warm, total=8, concurrency=8)
            assert report["provider_calls"] == expected

    asyncio.run(check())


def test_repeated_query_sets(monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "find_cache_capacity", 256)
    for count in (120, 160):
        report = asyncio.run(scenario("cycling", count, total=3 * count, concurrency=20))
        assert report["provider_calls"] == count
