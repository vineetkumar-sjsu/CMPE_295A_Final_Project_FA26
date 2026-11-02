"""Typed calls to control-api `/internal/v1` (04 §3), as the broker uses them."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from am_broker.upstream import TtlCache, Upstream


class ControlClient:
    def __init__(self, upstream: Upstream, cache_s: float) -> None:
        self.up = upstream
        self._status = TtlCache(cache_s)
        self._backends = TtlCache(cache_s)

    # --- run lifecycle ----------------------------------------------------------------

    async def run_status(self, run_id: str, *, fresh: bool = False) -> dict[str, Any]:
        if fresh:
            self._status.invalidate(run_id)

        async def load() -> dict[str, Any]:
            data: dict[str, Any] = await self.up.json("GET", f"/internal/v1/runs/{run_id}/status")
            return data

        result: dict[str, Any] = await self._status.get(run_id, load)
        return result

    def forget_status(self, run_id: str) -> None:
        self._status.invalidate(run_id)

    async def attempt(self, run_id: str, attempt: int, op: str, body: dict[str, Any]) -> Any:
        return await self.up.json(
            "POST",
            f"/internal/v1/runs/{run_id}/attempts/{attempt}/{op}",
            json=body,
            idempotent=op in ("heartbeat", "events", "result", "start"),
        )

    # --- input requests & actions -----------------------------------------------------

    async def create_input_request(self, run_id: str, body: dict[str, Any]) -> dict[str, Any]:
        data: dict[str, Any] = await self.up.json(
            "POST", f"/internal/v1/runs/{run_id}/input-requests", json=body, idempotent=True
        )
        return data

    async def input_request_by_key(self, run_id: str, key: str) -> dict[str, Any]:
        data: dict[str, Any] = await self.up.json(
            "GET", f"/internal/v1/runs/{run_id}/input-requests/by-key/{quote(key, safe='')}"
        )
        return data

    async def wait_input_request(self, run_id: str, request_id: str, wait: int) -> dict[str, Any]:
        data: dict[str, Any] = await self.up.json(
            "GET",
            f"/internal/v1/runs/{run_id}/input-requests/{quote(request_id, safe='')}",
            params={"wait": wait},
            timeout_s=wait + 10.0,
        )
        return data

    async def action(self, run_id: str, op: str, body: dict[str, Any]) -> dict[str, Any]:
        data: dict[str, Any] = await self.up.json(
            "POST", f"/internal/v1/runs/{run_id}/actions/{op}", json=body, idempotent=True
        )
        return data

    # --- usage, tool calls, policy ----------------------------------------------------

    async def report_llm_usage(self, body: dict[str, Any]) -> None:
        await self.up.json("POST", "/internal/v1/usage/llm", json=body, idempotent=False)

    async def record_tool_call(self, body: dict[str, Any]) -> str:
        data = await self.up.json("POST", "/internal/v1/tool-calls", json=body, idempotent=False)
        return str(data["tool_call_id"])

    async def finish_tool_call(self, tool_call_id: str, body: dict[str, Any]) -> None:
        await self.up.json(
            "POST", f"/internal/v1/tool-calls/{tool_call_id}/finish", json=body, idempotent=True
        )

    async def backend(self, installation_id: str, connector: str) -> dict[str, Any]:
        async def load() -> dict[str, Any]:
            data: dict[str, Any] = await self.up.json(
                "GET", f"/internal/v1/installations/{installation_id}/backends/{connector}"
            )
            return data

        result: dict[str, Any] = await self._backends.get((installation_id, connector), load)
        return result

    async def policy_evaluate(self, body: dict[str, Any]) -> dict[str, Any]:
        # Idempotent per (run_id, tool, idempotency_key) on the control side (05 §3.3 7.2).
        data: dict[str, Any] = await self.up.json(
            "POST", "/internal/v1/policy/evaluate", json=body, idempotent=True
        )
        return data

    async def knowledge_search(self, body: dict[str, Any]) -> dict[str, Any]:
        data: dict[str, Any] = await self.up.json(
            "POST", "/internal/v1/knowledge/search", json=body, idempotent=True
        )
        return data
