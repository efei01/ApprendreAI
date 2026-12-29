import threading
import time
from collections import deque
from collections.abc import Callable


class SlidingWindowRateLimiter:
    """Allows at most `max_requests` per `window_seconds` for each key (e.g. a client IP).

    State lives in this process's memory. That is enough for one backend instance;
    with several instances each would count separately, and a shared store
    (e.g. Redis) would be needed. It also resets when the server restarts.
    """

    # Above this many tracked keys, forget keys that have no recent requests.
    _MAX_TRACKED_KEYS = 10_000

    def __init__(self, max_requests: int, window_seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        # Route handlers run in a thread pool, so two requests can arrive at once.
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        """Record a request for `key` and return whether it is within the limit."""
        now = self._clock()
        with self._lock:
            if len(self._hits) > self._MAX_TRACKED_KEYS:
                self._forget_idle_keys(now)
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - self.window_seconds:
                hits.popleft()
            if len(hits) >= self.max_requests:
                return False
            hits.append(now)
            return True

    def _forget_idle_keys(self, now: float) -> None:
        cutoff = now - self.window_seconds
        for key in [k for k, hits in self._hits.items() if not hits or hits[-1] <= cutoff]:
            del self._hits[key]
