"""CP1 smoke test: every service is up and the proxy routes work."""

import httpx
import pytest

pytestmark = pytest.mark.e2e

DIRECT = {
    "control-api": "http://localhost:8000/healthz",
    "broker": "http://localhost:8100/healthz",
    "broker-internal": "http://localhost:8101/healthz",
    "runtime": "http://localhost:8200/healthz",
    "llm-gateway": "http://localhost:8300/healthz",
    "demo-saas": "http://localhost:8400/healthz",
}


@pytest.mark.parametrize("name", sorted(DIRECT))
def test_service_healthz(name: str) -> None:
    assert httpx.get(DIRECT[name], timeout=5).json() == {"status": "ok"}


def test_proxy_routes_api(client: httpx.Client) -> None:
    assert client.get("/api/v1/healthz").json() == {"status": "ok"}


def test_proxy_serves_web(client: httpx.Client) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert '<div id="root">' in response.text


def test_proxy_does_not_expose_demo_saas_admin(client: httpx.Client) -> None:
    # Only /sandbox/ui/* is routed to demo-saas; everything else under /sandbox falls to the SPA.
    assert '<div id="root">' in client.get("/sandbox/admin/v1/datasets").text
