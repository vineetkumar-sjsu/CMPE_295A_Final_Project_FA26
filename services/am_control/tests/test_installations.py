"""P1-VK-06 (+P2-VK-02 parts): install validation order, modes, workspaces, PATCH, DELETE."""

import httpx
from am_control.db import models as m
from sqlalchemy import select


async def _setup(h, manifest=None):  # type: ignore[no-untyped-def]
    await h.signup("dev@example.com", ["developer"])
    dev = await h.token("dev@example.com")
    man = manifest or h.echo_manifest(
        slug="greeter",
        modes=["ready_to_use", "configurable"],
        configuration_schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["max_tickets"],
            "properties": {
                "max_tickets": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
                "tone": {"enum": ["friendly", "formal"], "default": "friendly"},
            },
        },
        ready_to_use={"defaults": {"max_tickets": 5}},
    )
    await h.publish(dev, h.make_bundle(man))
    h.mock_demo_saas()
    return dev


CAPS = ["input:ask", "llm:mock", "tool:helpdesk.list_tickets"]


async def test_ready_to_use_stores_defaults(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    await _setup(h)
    buyer = await h.signup("b@example.com")
    inst = await h.install(buyer, "greeter")
    assert inst["config"] == {"max_tickets": 5, "tone": "friendly"}
    assert inst["mode"] == "ready_to_use" and inst["readiness"] == {"ready": True, "missing": []}
    assert inst["sandbox_workspace_id"] == "ws_0000000000000001"
    assert inst["sandbox_url"].endswith("/sandbox/ui/workspaces/ws_0000000000000001")
    assert inst["policy"]["timezone"] == "UTC"


async def test_configurable_applies_schema_defaults(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    await _setup(h)
    buyer = await h.signup("b@example.com")
    inst = await h.install(buyer, "greeter", mode="configurable", config={"max_tickets": 3})
    assert inst["config"] == {"max_tickets": 3, "tone": "friendly"}


async def test_validation_errors_in_order(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    await _setup(h)
    c, csrf = await h.signup("b@example.com")

    async def post(**body):  # type: ignore[no-untyped-def]
        base = {
            "agent_slug": "greeter",
            "mode": "ready_to_use",
            "config": {},
            "approved_permissions": CAPS,
        }
        r = await c.post("/api/v1/installations", headers=csrf, json={**base, **body})
        return r.status_code, r.json().get("error", {}).get("code")

    assert await post(agent_slug="missing") == (404, "NOT_FOUND")
    assert await post(version_id="00000000-0000-4000-8000-000000000000") == (404, "NOT_FOUND")
    # step 3 beats step 4 (both wrong): CONFIG_INVALID first
    assert await post(config={"max_tickets": 1}, approved_permissions=[]) == (422, "CONFIG_INVALID")
    assert await post(mode="configurable", config={"max_tickets": 99}) == (422, "CONFIG_INVALID")
    status, code = await post(approved_permissions=CAPS[:1])
    assert (status, code) == (422, "PERMISSIONS_NOT_APPROVED")
    r = await c.post(
        "/api/v1/installations",
        headers=csrf,
        json={
            "agent_slug": "greeter",
            "mode": "ready_to_use",
            "config": {},
            "approved_permissions": [*CAPS[:2], "tool:x.y"],
        },
    )
    assert r.json()["error"]["details"] == {
        "missing": ["tool:helpdesk.list_tickets"],
        "extra": ["tool:x.y"],
    }
    assert await post(policy={"blocked_tools": ["nope.tool"]}) == (422, "POLICY_INVALID")
    assert (await post())[0] == 201
    assert await post() == (409, "ALREADY_INSTALLED")


async def test_mode_not_supported_and_version_not_available(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    man = h.echo_manifest(slug="cfg-only", modes=["configurable"])
    man.pop("ready_to_use")
    await _setup(h, man)
    c, csrf = await h.signup("b@example.com")
    caps = CAPS
    r = await c.post(
        "/api/v1/installations",
        headers=csrf,
        json={"agent_slug": "cfg-only", "mode": "ready_to_use", "approved_permissions": caps},
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "MODE_NOT_SUPPORTED"
    dev = await h.token("dev@example.com")
    r = await h.client.post(
        "/api/v1/developer/versions",
        headers=dev,
        files={
            "bundle": ("b.tar.gz", h.make_bundle({**man, "version": "0.2.0"}), "application/gzip")
        },
    )
    vid = r.json()["id"]  # not built yet
    r = await c.post(
        "/api/v1/installations",
        headers=csrf,
        json={
            "agent_slug": "cfg-only",
            "version_id": vid,
            "mode": "configurable",
            "approved_permissions": caps,
        },
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "VERSION_NOT_AVAILABLE"


async def test_demo_saas_failure_creates_nothing(client: httpx.AsyncClient, h, ctx) -> None:  # type: ignore[no-untyped-def]
    await _setup(h)
    h.mock.post("http://demo-saas:8400/admin/v1/workspaces").mock(
        return_value=httpx.Response(500, json={"error": {"code": "INTERNAL", "message": "x"}})
    )
    c, csrf = await h.signup("b@example.com")
    r = await c.post(
        "/api/v1/installations",
        headers=csrf,
        json={"agent_slug": "greeter", "mode": "ready_to_use", "approved_permissions": CAPS},
    )
    assert r.status_code == 502 and r.json()["error"]["code"] == "UPSTREAM_ERROR"
    async with ctx.sessionmaker() as s:
        assert (await s.execute(select(m.Installation))).scalars().all() == []


async def test_get_list_patch_delete_and_tenant_isolation(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    await _setup(h)
    buyer = await h.signup("b@example.com")
    c, csrf = buyer
    inst = await h.install(buyer, "greeter", mode="configurable", config={"max_tickets": 2})
    assert [i["id"] for i in (await c.get("/api/v1/installations")).json()["items"]] == [inst["id"]]
    r = await c.patch(
        f"/api/v1/installations/{inst['id']}",
        headers=csrf,
        json={"config": {"max_tickets": 7, "tone": "formal"}},
    )
    assert r.status_code == 200 and r.json()["config"] == {"max_tickets": 7, "tone": "formal"}
    r = await c.patch(
        f"/api/v1/installations/{inst['id']}", headers=csrf, json={"config": {"max_tickets": 0}}
    )
    assert r.json()["error"]["code"] == "CONFIG_INVALID"
    other, ocsrf = await h.signup("o@example.com")
    assert (await other.get(f"/api/v1/installations/{inst['id']}")).status_code == 404
    assert (
        await other.delete(f"/api/v1/installations/{inst['id']}", headers=ocsrf)
    ).status_code == 404
    assert (await c.delete(f"/api/v1/installations/{inst['id']}", headers=csrf)).status_code == 204
    assert (await c.get(f"/api/v1/installations/{inst['id']}")).status_code == 404
    assert any(call.request.method == "DELETE" for call in h.mock.calls)
    # reinstall after delete is allowed (one live installation per tenant+agent)
    await h.install(buyer, "greeter")
