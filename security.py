from __future__ import annotations

from collections import defaultdict, deque
import time


class RateLimiter:
    """In-memory per-user sliding-window limiter. Use Redis if deploying multiple bot workers."""

    def __init__(self, max_events: int = 8, period_seconds: float = 10.0) -> None:
        if max_events <= 0:
            raise ValueError("max_events must be greater than 0")
        if period_seconds <= 0:
            raise ValueError("period_seconds must be greater than 0")

        self.max_events = int(max_events)
        self.period_seconds = float(period_seconds)
        self.events: dict[int, deque[float]] = defaultdict(deque)
        self._last_cleanup = time.monotonic()
        self._cleanup_interval = max(30.0, self.period_seconds * 3.0)

    def _prune_queue(self, queue: deque[float], now: float) -> None:
        cutoff = now - self.period_seconds
        while queue and queue[0] <= cutoff:
            queue.popleft()

    def cleanup_idle_users(self, now: float | None = None) -> None:
        current = time.monotonic() if now is None else now
        stale_keys: list[int] = []
        for uid, queue in self.events.items():
            self._prune_queue(queue, current)
            if not queue:
                stale_keys.append(uid)
        for uid in stale_keys:
            del self.events[uid]
        self._last_cleanup = current

    def allow(self, user_id: int) -> bool:
        now = time.monotonic()
        if now - self._last_cleanup >= self._cleanup_interval:
            self.cleanup_idle_users(now)

        queue = self.events[user_id]
        self._prune_queue(queue, now)

        if len(queue) >= self.max_events:
            return False

        queue.append(now)
        return True


def is_positive_int(value: str | int | None, maximum: int = 1_000_000) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if maximum < 1:
        return None

    try:
        if isinstance(value, int):
            number = value
        else:
            cleaned = value.strip()
            if not cleaned:
                return None
            number = int(cleaned)
    except (TypeError, ValueError):
        return None

    if number <= 0 or number > maximum:
        return None

    return number
