"""Outbound clients: control-api, llm-gateway and demo-saas (05 intro, §3).

One shared `httpx.AsyncClient` per upstream with the pool sizes from 05 (control 200,
llm-gateway 100, demo-saas 100). Errors are normalised:

- a 4xx answer carrying the platform error envelope is re-raised as the same `ApiError`
  (status, code, message, details), so upstream codes such as `RUN_CANCELLED`,
  `NEEDS_CONNECTION` or `BUDGET_EXCEEDED` reach the agent unchanged;
- network failures and 5xx answers become `502 UPSTREAM_ERROR` (after the retries of
  02 §5 item 11 for idempotent calls).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from am_common.errors import ApiError

RETRY_STATUSES = {502, 503, 504}
BACKOFF_S = (0.5, 1.0, 2.0)


class UpstreamError(Exception):
    """A non-envelope failure talking to an upstream (network, 5xx, bad body)."""

    def __init__(self, service: str, message: str, status: int | None = None) -> None:
        super().__init__(f"{service}: {message}")
        self.service = service
        self.status = status


def envelope(response: httpx.Response) -> dict[str, Any] | None:
    try:
        body = response.json()
    except ValueError:
        return None
    err = body.get("error") if isinstance(body, dict) else None
    return err if isinstance(err, dict) and "code" in err else None


class Upstream:
    def __init__(
        self,
        service: str,
        base_url: str,
        token: str,
        *,
        max_connections: int,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.service = service
        self.client = httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout_s,
            headers={"Authorization": f"Bearer {token}"},
            limits=httpx.Limits(max_connections=max_connections),
            transport=transport,
        )

    async def raw(
        self,
        method: str,
        path: str,
        *,
        idempotent: bool | None = None,
        request_id: str | None = None,
        timeout_s: float | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        """The response (any status), or `UpstreamError` for network failures/5xx."""
        retry = method.upper() == "GET" if idempotent is None else idempotent
        headers = dict(kwargs.pop("headers", {}) or {})
        if request_id:
            headers["X-Request-Id"] = request_id
        if timeout_s is not None:
            kwargs["timeout"] = timeout_s
        for attempt in range(len(BACKOFF_S) + 1):
            last = attempt == len(BACKOFF_S)
            try:
                r = await self.client.request(method, path, headers=headers, **kwargs)
            except httpx.TransportError as exc:
                if not retry or last:
                    raise UpstreamError(self.service, f"{type(exc).__name__}: {exc}") from exc
            else:
                if r.status_code in RETRY_STATUSES and retry and not last:
                    pass
                elif r.status_code >= 500:
                    err = envelope(r)
                    if err is not None and r.status_code == 503:
                        return r  # e.g. MODEL_UNAVAILABLE: a meaningful, documented code
                    raise UpstreamError(self.service, f"HTTP {r.status_code}", r.status_code)
                else:
                    return r
            await asyncio.sleep(BACKOFF_S[attempt])
        raise RuntimeError("unreachable")

    async def call(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Like `raw`, but 4xx/503 envelopes become `ApiError`s and other failures 502."""
        try:
            r = await self.raw(method, path, **kwargs)
        except UpstreamError as exc:
            raise ApiError(
                502, "UPSTREAM_ERROR", f"{self.service} is unavailable", {"service": self.service}
            ) from exc
        if r.status_code >= 400:
            err = envelope(r)
            if err is None:
                raise ApiError(
                    502,
                    "UPSTREAM_ERROR",
                    f"{self.service} answered HTTP {r.status_code}",
                    {"service": self.service},
                )
            raise ApiError(
                r.status_code,
                str(err["code"]),
                str(err.get("message", "")),
                err.get("details") or {},
            )
        return r

    async def json(self, method: str, path: str, **kwargs: Any) -> Any:
        r = await self.call(method, path, **kwargs)
        if r.status_code == 204 or not r.content:
            return None
        return r.json()

    async def aclose(self) -> None:
        await self.client.aclose()


class TtlCache:
    """A tiny per-key TTL cache (run status, back ends; `AM_STATUS_CACHE_S`)."""

    def __init__(self, ttl_s: float, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.ttl_s = ttl_s
        self._clock = clock
        self._items: dict[Any, tuple[float, Any]] = {}

    async def get(self, key: Any, load: Callable[[], Awaitable[Any]]) -> Any:
        now = self._clock()
        hit = self._items.get(key)
        if hit is not None and hit[0] > now:
            return hit[1]
        value = await load()
        if self.ttl_s > 0:
            self._items[key] = (now + self.ttl_s, value)
            if len(self._items) > 10_000:  # bound memory: drop expired entries
                self._items = {k: v for k, v in self._items.items() if v[0] > now}
        return value

    def invalidate(self, key: Any) -> None:
        self._items.pop(key, None)
