"""Process-local backoff for one application's Tavily provider."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import ceil
from threading import Lock
from time import monotonic

from app.api.error_handlers import AppError


def retry_seconds(header: str | None) -> int:
    value = (header or "").strip()
    if value.isascii() and value.isdecimal() and len(value) <= 10:
        return int(value)
    try:
        deadline = parsedate_to_datetime(value)
        if deadline.tzinfo is not None:
            return max(0, ceil((deadline - datetime.now(timezone.utc)).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        pass
    return 30


class ProviderCooldown:
    def __init__(self, clock=monotonic):
        self.clock = clock
        self.until = 0.0
        self.lock = Lock()

    def check(self, delay: int | None = None) -> None:
        with self.lock:
            now = self.clock()
            if delay is not None:
                # Completions from overlapping calls must not shorten the cooldown.
                self.until = max(self.until, now + delay)
            remaining = max(0, ceil(self.until - now))
        if remaining or delay is not None:
            raise AppError("internal", "Search provider rate limited. Retry later.",
                           502, retry_after=remaining)
