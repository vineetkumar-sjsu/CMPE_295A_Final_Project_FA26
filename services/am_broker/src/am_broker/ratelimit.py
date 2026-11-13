"""Per-run-token rate limit on `/sdk/v1` (11 §P2-SP-05): 50 requests/s, then 429.

A token bucket per bearer token (capacity = rate, refilled continuously). It runs before the
token is verified, so a flood of requests costs no control-api status lookups; buckets are keyed
by a hash of the token, never the token itself. In-process only: the broker runs as one replica
(05 §1).
"""

from __future__ import annotations

import hashlib
import math
import time
from collections.abc import Awaitable, Callable

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

MAX_BUCKETS = 50_000


class TokenBuckets:
    def __init__(self, rate: float, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.rate = rate
        self.capacity = rate
        self._clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}  # key -> (tokens, last refill)

    def take(self, key: str) -> float:
        """Spend one token. Returns 0 if allowed, else the seconds until one is available."""
        now = self._clock()
        tokens, last = self._buckets.get(key, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - last) * self.rate)
        if tokens >= 1:
            self._buckets[key] = (tokens - 1, now)
            if len(self._buckets) > MAX_BUCKETS:
                self._prune(now)
            return 0.0
        self._buckets[key] = (tokens, now)
        return (1 - tokens) / self.rate

    def _prune(self, now: float) -> None:
        # A bucket idle for a full refill period is indistinguishable from a new one.
        horizon = self.capacity / self.rate
        self._buckets = {k: v for k, v in self._buckets.items() if now - v[1] < horizon}


def rate_limit_middleware(
    rate: float, *, prefix: str = "/sdk/v1"
) -> Callable[[Request, Callable[[Request], Awaitable[Response]]], Awaitable[Response]]:
    buckets = TokenBuckets(rate)

    async def middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        auth = request.headers.get("authorization", "")
        if rate <= 0 or not request.url.path.startswith(prefix) or not auth:
            return await call_next(request)
        key = hashlib.sha256(auth.encode()).hexdigest()[:32]
        wait = buckets.take(key)
        if wait <= 0:
            return await call_next(request)
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": str(max(1, math.ceil(wait)))},
            content={
                "error": {
                    "code": "RATE_LIMITED",
                    "message": f"More than {rate:g} requests per second for this run token",
                    "details": {"limit_per_s": rate},
                    "request_id": str(
                        getattr(request.state, "request_id", "")
                        or request.headers.get("x-request-id", "")
                    ),
                }
            },
        )

    return middleware
