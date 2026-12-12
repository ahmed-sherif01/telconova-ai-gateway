import math
import time
from collections import defaultdict, deque


class SlidingWindowLimiter:
    """Per-client limit over a rolling 60 s window. In-memory: one gateway replica."""

    def __init__(self, per_minute: int, window_s: float = 60.0) -> None:
        self.per_minute = per_minute
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, client: str, now: float | None = None) -> int | None:
        """Record a hit and return None, or return the seconds to wait if over the limit."""
        now = time.monotonic() if now is None else now
        hits = self._hits[client]
        while hits and hits[0] <= now - self.window_s:
            hits.popleft()
        if len(hits) >= self.per_minute:
            return max(1, math.ceil(hits[0] + self.window_s - now))
        hits.append(now)
        return None
