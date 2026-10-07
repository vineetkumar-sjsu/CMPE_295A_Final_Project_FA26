"""Typed wrappers over `InternalClient` for the services control-api/worker call.

broker (I-5/I-6), runtime (I-7), demo-saas (I-11), llm-gateway (I-9). Wire shapes follow
docs/plan/05 §5, 06 §1-3. Errors surface as `UpstreamError`.
"""

from typing import Any

import httpx
from am_common.http import InternalClient


class UpstreamError(Exception):
    def __init__(self, service: str, status: int | None, code: str | None, message: str):
        super().__init__(f"{service}: {status} {code} {message}")
        self.service = service
        self.status = status
        self.code = code
        self.message = message


def _raise_for(service: str, r: httpx.Response) -> None:
    if r.status_code < 400:
        return
    code = None
    message = r.text[:500]
    try:
        body = r.json()
        code = body.get("error", {}).get("code")
        message = body.get("error", {}).get("message", message)
    except ValueError:
        pass
    raise UpstreamError(service, r.status_code, code, message)


class _Base:
    service = "upstream"

    def __init__(self, base_url: str, token: str, timeout_s: float = 10.0) -> None:
        self.http = InternalClient(base_url, token, timeout_s=timeout_s)

    async def _call(
        self, method: str, path: str, *, idempotent: bool | None = None, **kw: Any
    ) -> httpx.Response:
        try:
            r = await self.http.request(method, path, idempotent=idempotent, **kw)
        except httpx.HTTPError as exc:
            raise UpstreamError(self.service, None, "UNAVAILABLE", str(exc)) from exc
        _raise_for(self.service, r)
        return r

    async def aclose(self) -> None:
        await self.http.aclose()


class BrokerClient(_Base):
    service = "broker"

    async def mint_run_token(self, body: dict[str, Any]) -> dict[str, Any]:
        r = await self._call("POST", "/internal/v1/run-tokens", idempotent=True, json=body)
        data: dict[str, Any] = r.json()
        return data

    async def encrypt_secret(self, body: dict[str, Any]) -> dict[str, Any]:
        """POST /internal/v1/secrets; 422 LIVE_KEY_NOT_ALLOWED / VALIDATION_ERROR raise."""
        r = await self._call("POST", "/internal/v1/secrets", idempotent=False, json=body)
        data: dict[str, Any] = r.json()
        return data


class RuntimeClient(_Base):
    service = "runtime"

    async def create_build(self, body: dict[str, Any]) -> dict[str, Any]:
        # Idempotent by version_id (06 §1.1).
        r = await self._call("POST", "/internal/v1/builds", idempotent=True, json=body)
        data: dict[str, Any] = r.json()
        return data

    async def get_build(self, build_id: str) -> dict[str, Any]:
        r = await self._call("GET", f"/internal/v1/builds/{build_id}")
        data: dict[str, Any] = r.json()
        return data

    async def get_build_log(self, build_id: str) -> str:
        r = await self._call("GET", f"/internal/v1/builds/{build_id}/log")
        return r.text

    async def create_container(self, body: dict[str, Any]) -> dict[str, Any]:
        # Idempotent: container_ref is deterministic (06 §1.2).
        r = await self._call("POST", "/internal/v1/containers", idempotent=True, json=body)
        data: dict[str, Any] = r.json()
        return data

    async def get_container(self, ref: str) -> dict[str, Any]:
        r = await self._call("GET", f"/internal/v1/containers/{ref}")
        data: dict[str, Any] = r.json()
        return data

    async def stop_container(self, ref: str, grace_s: int = 10) -> None:
        await self._call(
            "POST",
            f"/internal/v1/containers/{ref}/stop",
            idempotent=True,
            json={"grace_s": grace_s},
        )

    async def delete_container(self, ref: str) -> None:
        try:
            await self._call("DELETE", f"/internal/v1/containers/{ref}", idempotent=True)
        except UpstreamError as exc:
            if exc.status != 404:
                raise


class DemoSaasClient(_Base):
    service = "demo-saas"

    async def create_workspace(self, dataset: str, patch: dict[str, Any] | None = None) -> str:
        body: dict[str, Any] = {"dataset": dataset}
        if patch:
            body["patch"] = patch
        r = await self._call("POST", "/admin/v1/workspaces", idempotent=False, json=body)
        return str(r.json()["workspace_id"])

    async def delete_workspace(self, workspace_id: str) -> None:
        try:
            await self._call("DELETE", f"/admin/v1/workspaces/{workspace_id}", idempotent=True)
        except UpstreamError as exc:
            if exc.status != 404:
                raise

    async def get_state(self, workspace_id: str) -> dict[str, Any]:
        r = await self._call("GET", f"/admin/v1/workspaces/{workspace_id}/state")
        data: dict[str, Any] = r.json()
        return data

    async def set_webhook(self, workspace_id: str, url: str, secret: str) -> None:
        await self._call(
            "PUT",
            f"/admin/v1/workspaces/{workspace_id}/webhook",
            idempotent=True,
            json={"url": url, "secret": secret},
        )

    async def dataset_documents(self, dataset: str) -> list[dict[str, Any]]:
        r = await self._call("GET", f"/admin/v1/datasets/{dataset}/documents")
        docs: list[dict[str, Any]] = r.json()["documents"]
        return docs


class LlmGatewayClient(_Base):
    service = "llm-gateway"

    async def embed(self, texts: list[str]) -> list[list[float]]:
        r = await self._call("POST", "/internal/v1/embed", idempotent=True, json={"texts": texts})
        vectors: list[list[float]] = r.json()["vectors"]
        return vectors

    async def put_mock_rules(self, run_id: str, rules: list[dict[str, Any]]) -> None:
        await self._call(
            "PUT", f"/internal/v1/mock-rules/runs/{run_id}", idempotent=True, json={"rules": rules}
        )


class Clients:
    def __init__(
        self,
        broker: BrokerClient,
        runtime: RuntimeClient,
        demo_saas: DemoSaasClient,
        llm: LlmGatewayClient,
    ) -> None:
        self.broker = broker
        self.runtime = runtime
        self.demo_saas = demo_saas
        self.llm = llm

    @classmethod
    def from_settings(cls, s: Any) -> "Clients":
        return cls(
            broker=BrokerClient(s.broker_url, s.internal_token),
            runtime=RuntimeClient(s.runtime_url, s.internal_token),
            demo_saas=DemoSaasClient(s.demo_saas_url, s.internal_token),
            llm=LlmGatewayClient(s.llm_gateway_url, s.internal_token, timeout_s=60.0),
        )

    async def aclose(self) -> None:
        for c in (self.broker, self.runtime, self.demo_saas, self.llm):
            await c.aclose()
