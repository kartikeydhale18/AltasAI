import asyncio
from threading import Event

from app.services.retrieval_service import RetrievalService


def test_open_keeps_event_loop_responsive(monkeypatch):
    service = RetrievalService()
    started, release = Event(), Event()

    def slow_read(url, slice_id):
        started.set()
        assert release.wait(3)
        return slice_id

    monkeypatch.setattr(service, "_open_slice", slow_read)

    async def run():
        task = asyncio.create_task(service.open_slice("https://example.org", "slice"))
        try:
            for _ in range(100):
                if started.is_set():
                    break
                await asyncio.sleep(0.01)
            assert started.is_set()
            assert not task.done()
        finally:
            release.set()
        # Keep the loop active while the worker completes.
        while not task.done():
            await asyncio.sleep(0.01)
        assert await task == "slice"

    asyncio.run(run())
