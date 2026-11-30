"""Internal service-to-service HTTP client with the retry rules of docs/plan/02 §5 item 11."""

import asyncio
from typing import Any

import httpx

RETRY_STATUSES = {502, 503, 504}
BACKOFF_S = (0.5, 1.0, 2.0)


class InternalClient:
    def __init__(self, base_url: str, internal_token: str, timeout_s: float = 10.0) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout_s,
            headers={"Authorization": f"Bearer {internal_token}"},
        )

    async def request(
        self,
        method: str,
        path: str,
        *,
        idempotent: bool | None = None,
        request_id: str | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        """Retries GETs (and calls marked idempotent) on connect errors and 502/503/504."""
        retry = method.upper() == "GET" if idempotent is None else idempotent
        headers = dict(kwargs.pop("headers", {}) or {})
        if request_id:
            headers["X-Request-Id"] = request_id
        for attempt in range(len(BACKOFF_S) + 1):
            try:
                response = await self._client.request(method, path, headers=headers, **kwargs)
            except httpx.TransportError:
                if not retry or attempt == len(BACKOFF_S):
                    raise
            else:
                if not (
                    retry and response.status_code in RETRY_STATUSES and attempt < len(BACKOFF_S)
                ):
                    return response
            await asyncio.sleep(BACKOFF_S[attempt])
        raise RuntimeError("unreachable")

    async def aclose(self) -> None:
        await self._client.aclose()
