"""In-process sliding-window rate limiter for the public (unauthenticated) endpoints.

One API process keeps its own counts. With several API replicas the effective limit is
multiplied; production should also limit at the gateway or move this to Redis
(docs/decisions/0008-delivery-provisional-rules.md).
"""

from __future__ import annotations

import threading
import time
from collections import deque

from fastapi import Request

from gbo_api.shared.errors import ApiError


class RateLimiter:
    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                retry = max(1, int(hits[0] + self.window - now) + 1)
                raise ApiError(
                    429,
                    "RATE_LIMITED",
                    "Too many requests. Please wait a few minutes and try again.",
                    headers={"Retry-After": str(retry)},
                )
            hits.append(now)
            if len(self._hits) > 10_000:  # bound memory: drop idle keys
                for k in [k for k, v in self._hits.items() if not v]:
                    del self._hits[k]


def client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"
