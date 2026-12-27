"""Per-application cache of serialized, public /find responses only."""
import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from threading import Lock
from time import monotonic

from app.schemas.find import FindResponse


class SearchCache:
    def __init__(self, capacity: int = 256, clock=monotonic):
        self.capacity = capacity
        self.clock = clock
        self.entries: OrderedDict[tuple, tuple[float, bytes]] = OrderedDict()
        # Reused entries can occupy up to half the cache. The remaining
        # slots admit new searches even during a long scan of unique queries.
        self.protected: OrderedDict[tuple, None] = OrderedDict()
        self.lock = Lock()
        self.pending: dict[tuple, asyncio.Task[FindResponse]] = {}

    async def get_or_load(
        self, key: tuple, load: Callable[[], Awaitable[FindResponse]], ttl: int,
    ) -> FindResponse:
        """Share one pending public lookup per key on the current event loop."""
        cached = self.get(key)
        if cached is not None:
            return cached

        async def populate():
            response = await load()
            self.put(key, response, ttl)
            return response

        # Tasks cannot be awaited from another event loop. Only the completed
        # serialized entries are shared across loops.
        pending_key = (asyncio.get_running_loop(), key)
        task = self.pending.get(pending_key)
        if task is None:
            task = asyncio.create_task(populate())
            self.pending[pending_key] = task

            def release(done):
                self.pending.pop(pending_key, None)
                if not done.cancelled():
                    done.exception()  # Observe errors even if all callers disconnected.

            task.add_done_callback(release)
        response = await asyncio.shield(task)
        return response.model_copy(deep=True)

    def get(self, key: tuple) -> FindResponse | None:
        with self.lock:
            entry = self.entries.get(key)
            if entry is None:
                return None
            expires, data = entry
            if self.clock() >= expires:
                del self.entries[key]
                self.protected.pop(key, None)
                return None
            self.entries.move_to_end(key)
            self.protected[key] = None
            self.protected.move_to_end(key)
            if len(self.protected) > self.capacity // 2:
                self.protected.popitem(last=False)
        return FindResponse.model_validate_json(data)

    def put(self, key: tuple, response: FindResponse, ttl: int) -> None:
        if not response.results:
            return
        data = response.model_dump_json().encode()
        with self.lock:
            self.entries[key] = (self.clock() + ttl, data)
            self.entries.move_to_end(key)
            if len(self.entries) > self.capacity:
                now = self.clock()
                # Expired entries are always evicted first, even if once popular.
                victim = next((k for k, (end, _) in self.entries.items() if end <= now), None)
                if victim is None:
                    victim = next(k for k in self.entries if k not in self.protected)
                del self.entries[victim]
                self.protected.pop(victim, None)
