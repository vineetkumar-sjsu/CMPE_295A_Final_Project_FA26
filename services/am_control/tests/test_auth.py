"""P1-VK-03: auth, sessions, CSRF, API tokens, RBAC."""

from datetime import timedelta

import httpx
from am_control.db import models as m
from am_control.services.core import utcnow
from sqlalchemy import select, update


async def test_signup_login_me_logout(client: httpx.AsyncClient, h, ctx) -> None:  # type: ignore[no-untyped-def]
    c, csrf = await h.signup("ann@example.com", ["buyer", "developer"])
    assert "am_session" in c.cookies and "am_csrf" in c.cookies
    me = (await c.get("/api/v1/auth/me")).json()["user"]
    assert me["email"] == "ann@example.com" and set(me["roles"]) == {"buyer", "developer"}
    assert (await c.post("/api/v1/auth/logout", headers=csrf)).status_code == 204
    c.cookies.clear()
    assert (await c.get("/api/v1/auth/me")).json()["error"]["code"] == "UNAUTHENTICATED"
    c2, _ = await h.login("ann@example.com", "password-123")
    assert (await c2.get("/api/v1/auth/me")).status_code == 200
    async with ctx.sessionmaker() as s:
        user = (
            await s.execute(select(m.User).where(m.User.email == "ann@example.com"))
        ).scalar_one()
        assert user.password_hash.startswith("$argon2id$")
        assert len((await s.execute(select(m.Session))).scalars().all()) == 1  # logout deleted


async def test_local_demo_domains_allowed(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    c, _ = await h.signup("dev@demo.local", ["developer"])
    assert (await c.get("/api/v1/auth/me")).json()["user"]["email"] == "dev@demo.local"
    r = await client.post(
        "/api/v1/auth/signup",
        json={
            "email": "not-an-email",
            "password": "password-123",
            "display_name": "x",
            "roles": ["buyer"],
        },
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_signup_errors(client: httpx.AsyncClient, h, ctx) -> None:  # type: ignore[no-untyped-def]
    await h.signup("dup@example.com")
    r = await client.post(
        "/api/v1/auth/signup",
        json={
            "email": "DUP@example.com",
            "password": "password-123",
            "display_name": "x",
            "roles": ["buyer"],
        },
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "EMAIL_TAKEN"
    r = await client.post(
        "/api/v1/auth/signup",
        json={
            "email": "x@example.com",
            "password": "short",
            "display_name": "x",
            "roles": ["buyer"],
        },
    )
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    r = await client.post(
        "/api/v1/auth/signup",
        json={
            "email": "x@example.com",
            "password": "password-123",
            "display_name": "x",
            "roles": ["admin"],
        },
    )
    assert r.status_code == 422  # admin is never self-assigned
    ctx.settings.signup_invite_code = "letmein"
    r = await client.post(
        "/api/v1/auth/signup",
        json={
            "email": "y@example.com",
            "password": "password-123",
            "display_name": "y",
            "roles": ["buyer"],
            "invite_code": "wrong",
        },
    )
    assert r.status_code == 403 and r.json()["error"]["code"] == "INVITE_REQUIRED"


async def test_login_errors_and_rate_limit(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    await h.signup("bob@example.com")
    for _ in range(10):
        r = await client.post(
            "/api/v1/auth/login", json={"email": "bob@example.com", "password": "nope-nope-1"}
        )
        assert r.status_code == 401 and r.json()["error"]["code"] == "INVALID_CREDENTIALS"
    r = await client.post(
        "/api/v1/auth/login", json={"email": "bob@example.com", "password": "password-123"}
    )
    assert r.status_code == 429 and r.json()["error"]["code"] == "RATE_LIMITED"


async def test_csrf_required_for_cookie_mutations(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    c, csrf = await h.signup("dev@example.com", ["developer"])
    r = await c.post("/api/v1/auth/tokens", json={"name": "x"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_FAILED"
    r = await c.post("/api/v1/auth/tokens", json={"name": "x"}, headers={"X-CSRF-Token": "bad"})
    assert r.json()["error"]["code"] == "CSRF_FAILED"
    assert (
        await c.post("/api/v1/auth/tokens", json={"name": "x"}, headers=csrf)
    ).status_code == 201


async def test_api_tokens(client: httpx.AsyncClient, h, ctx) -> None:  # type: ignore[no-untyped-def]
    await h.signup("dev2@example.com", ["developer"])
    r = await client.post(
        "/api/v1/auth/cli-token",
        json={"email": "dev2@example.com", "password": "password-123", "token_name": "laptop"},
    )
    assert r.status_code == 201
    body = r.json()
    raw = body["token"]
    assert raw.startswith("amp_") and len(raw) == 44 and body["prefix"] == raw[4:12]
    bearer = {"Authorization": f"Bearer {raw}"}
    # bearer auth skips CSRF
    r = await client.post("/api/v1/auth/tokens", json={"name": "ci"}, headers=bearer)
    assert r.status_code == 201
    listed = (await client.get("/api/v1/auth/tokens", headers=bearer)).json()["items"]
    assert {t["name"] for t in listed} == {"laptop", "ci"}
    assert all("token" not in t for t in listed)  # shown once only
    async with ctx.sessionmaker() as s:
        rows = (await s.execute(select(m.ApiToken))).scalars().all()
        assert all(len(t.token_hash) == 32 and raw.encode() not in t.token_hash for t in rows)
    assert (
        await client.delete(f"/api/v1/auth/tokens/{body['id']}", headers=bearer)
    ).status_code == 204
    assert (await client.get("/api/v1/auth/me", headers=bearer)).status_code == 401
    r = await client.post(
        "/api/v1/auth/cli-token",
        json={"email": "dev2@example.com", "password": "wrong-pass-1", "token_name": "x"},
    )
    assert r.json()["error"]["code"] == "INVALID_CREDENTIALS"


async def test_expired_session_is_401(client: httpx.AsyncClient, h, ctx) -> None:  # type: ignore[no-untyped-def]
    c, _ = await h.signup("exp@example.com")
    async with ctx.sessionmaker() as s:
        await s.execute(update(m.Session).values(expires_at=utcnow() - timedelta(seconds=1)))
        await s.commit()
    assert (await c.get("/api/v1/auth/me")).status_code == 401


async def test_wrong_role_and_other_tenant(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    buyer, _csrf = await h.signup("buyer@example.com", ["buyer"])
    r = await buyer.get("/api/v1/developer/agents")
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"
    dev, _dcsrf = await h.signup("dev3@example.com", ["developer"])
    r = await dev.get("/api/v1/installations")
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"
    # another tenant's object → 404 (installations are covered in test_installations)
    r = await buyer.get("/api/v1/runs/00000000-0000-4000-8000-000000000000")
    assert r.status_code == 404


async def test_bootstrap_admin_seeded(client: httpx.AsyncClient, ctx) -> None:  # type: ignore[no-untyped-def]
    r = await client.post(
        "/api/v1/auth/login",
        json={
            "email": ctx.settings.bootstrap_admin_email,
            "password": ctx.settings.bootstrap_admin_password,
        },
    )
    assert r.status_code == 200
    assert set(r.json()["user"]["roles"]) == {"admin", "developer"}
