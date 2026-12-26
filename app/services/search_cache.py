"""Per-application cache of serialized, public /find responses only."""
from collections import OrderedDict
from threading import Lock
from time import monotonic

from app.schemas.find import FindResponse


class SearchCache:
    def __init__(self, capacity: int = 128, clock=monotonic):
        self.capacity = capacity
        self.clock = clock
        self.entries: OrderedDict[tuple, tuple[float, bytes]] = OrderedDict()
        self.lock = Lock()

    def get(self, key: tuple) -> FindResponse | None:
        with self.lock:
            entry = self.entries.get(key)
            if entry is None:
                return None
            expires, data = entry
            if self.clock() >= expires:
                del self.entries[key]
                return None
            self.entries.move_to_end(key)
        return FindResponse.model_validate_json(data)

    def put(self, key: tuple, response: FindResponse, ttl: int) -> None:
        if not response.results:
            return
        data = response.model_dump_json().encode()
        with self.lock:
            self.entries[key] = (self.clock() + ttl, data)
            self.entries.move_to_end(key)
            if len(self.entries) > self.capacity:
                self.entries.popitem(last=False)
