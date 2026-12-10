"""A sliding-window rate limit, held in memory: it counts within one server process."""

import math
import threading
import time
from collections import deque
from collections.abc import Callable, Hashable


class RateLimiter:
    def __init__(
        self, limit: int, window_s: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit = limit
        self.window_s = window_s
        self._clock = clock
        self._hits: dict[Hashable, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: Hashable) -> int:
        """Count one request. 0 if it is allowed, else the seconds until one will be."""
        with self._lock:
            now = self._clock()
            if len(self._hits) > 10_000:  # forget keys with nothing left in the window
                self._hits = {
                    k: v for k, v in self._hits.items() if v and v[-1] > now - self.window_s
                }
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - self.window_s:
                hits.popleft()
            if len(hits) >= self.limit:
                return max(1, math.ceil(hits[0] + self.window_s - now))
            hits.append(now)
            return 0
