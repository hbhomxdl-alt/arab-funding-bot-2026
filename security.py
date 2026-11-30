from __future__ import annotations

import time
from collections import defaultdict, deque


class RateLimiter:
    """In-memory per-user limiter. Use Redis if deploying multiple bot workers."""
    def __init__(self, max_events: int = 8, period_seconds: int = 10):
        self.max_events = max_events
        self.period_seconds = period_seconds
        self.events: dict[int, deque[float]] = defaultdict(deque)

    def allow(self, user_id: int) -> bool:
        now = time.monotonic()
        queue = self.events[user_id]
        while queue and now - queue[0] > self.period_seconds:
            queue.popleft()
        if len(queue) >= self.max_events:
            return False
        queue.append(now)
        return True


def is_positive_int(value: str, maximum: int = 1_000_000) -> int | None:
    try:
        number = int(value.strip())
    except (TypeError, ValueError):
        return None
    if number <= 0 or number > maximum:
        return None
    return number
