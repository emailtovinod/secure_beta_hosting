"""In-process sliding-window rate limiter. Cloudflare's edge rate limiting is the first line of defence;
this one protects the OTP endpoints even if traffic reaches the origin by another path."""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    MAX_KEYS = 50_000

    def __init__(self):
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int, window_seconds: int) -> bool:
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > self.MAX_KEYS:   # bound memory: keys are attacker-influenced
                for k in [k for k, d in self._hits.items() if not d or d[-1] < now - 86400]:
                    del self._hits[k]
                if len(self._hits) > self.MAX_KEYS:
                    self._hits.clear()
            dq = self._hits[key]
            while dq and dq[0] < now - window_seconds:
                dq.popleft()
            if len(dq) >= limit:
                return False
            dq.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()
