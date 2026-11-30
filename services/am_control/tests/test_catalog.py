"""P1-VK-05: catalog list/search/filters/pagination, detail, permission views, tools."""

import httpx


async def _seed_agents(h):  # type: ignore[no-untyped-def]
    await h.signup("dev@example.com", ["developer"])
    dev = await h.token("dev@example.com")
    specs = [
        (
            "support-triage",
            "Support Triage",
            "Drafts replies to helpdesk tickets",
            "support",
            ["ready_to_use", "configurable"],
            {"model": "free", "price_cents": 0},
        ),
        (
            "refund-bot",
            "Refund Bot",
            "Refunds unhappy customers automatically",
            "support",
            ["configurable"],
            {"model": "per_run", "price_cents": 5},
        ),
        (
            "price-tuner",
            "Price Tuner",
            "Tunes prices from market data",
            "pricing",
            ["ready_to_use"],
            {"model": "monthly", "price_cents": 900},
        ),
    ]
    for slug, name, summary, cat, modes, pricing in specs:
        man = h.echo_manifest(
            slug=slug,
            name=name,
            summary=summary,
            category=cat,
            modes=modes,
            pricing=pricing,
            entrypoint_module="echo",
            description=f"{name}: {summary}.",
        )
        if "ready_to_use" not in modes:
            man.pop("ready_to_use")
        await h.publish(dev, h.make_bundle(man))
    return dev


async def test_list_search_filters(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    await _seed_agents(h)
    buyer, _ = await h.signup("b@example.com")
    items = (await buyer.get("/api/v1/catalog/agents")).json()["items"]
    assert {i["slug"] for i in items} == {"support-triage", "refund-bot", "price-tuner"}
    r = (await buyer.get("/api/v1/catalog/agents", params={"q": "helpdesk tickets"})).json()
    assert [i["slug"] for i in r["items"]] == ["support-triage"]
    r = (await buyer.get("/api/v1/catalog/agents", params={"q": "support"})).json()["items"]
    assert r[0]["slug"] == "support-triage"  # name match (weight A) ranks first
    r = (
        await buyer.get(
            "/api/v1/catalog/agents",
            params={"category": "support", "mode": "configurable", "pricing_model": "per_run"},
        )
    ).json()
    assert [i["slug"] for i in r["items"]] == ["refund-bot"]
    r = (await buyer.get("/api/v1/catalog/agents", params={"mode": "ready_to_use"})).json()
    assert {i["slug"] for i in r["items"]} == {"support-triage", "price-tuner"}
    item = items[0]
    assert item["latest_version"]["pricing"]["model"] in ("free", "per_run", "monthly")
    assert item["trust"]["cert_state"] == "not_required" and item["installed"] is False


async def test_pagination_is_stable(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    await _seed_agents(h)
    buyer, _ = await h.signup("b@example.com")
    seen, cursor = [], None
    while True:
        params = {"limit": 1, **({"cursor": cursor} if cursor else {})}
        page = (await buyer.get("/api/v1/catalog/agents", params=params)).json()
        seen += [i["slug"] for i in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    full = [i["slug"] for i in (await buyer.get("/api/v1/catalog/agents")).json()["items"]]
    assert seen == full and len(set(seen)) == 3


async def test_unlisted_hidden_and_admin_can_include(client: httpx.AsyncClient, h, ctx) -> None:  # type: ignore[no-untyped-def]
    dev = await _seed_agents(h)
    await client.post(
        "/api/v1/developer/agents/price-tuner/listing", json={"listed": False}, headers=dev
    )
    buyer, _ = await h.signup("b@example.com")
    slugs = {i["slug"] for i in (await buyer.get("/api/v1/catalog/agents")).json()["items"]}
    assert "price-tuner" not in slugs
    assert (await buyer.get("/api/v1/catalog/agents/price-tuner")).status_code == 404
    admin = await h.token(ctx.settings.bootstrap_admin_email, ctx.settings.bootstrap_admin_password)
    r = await client.get("/api/v1/catalog/agents", params={"include_unlisted": True}, headers=admin)
    assert "price-tuner" in {i["slug"] for i in r.json()["items"]}


async def test_detail_permissions_and_installed(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    await _seed_agents(h)
    h.mock_demo_saas()
    buyer = await h.signup("b@example.com")
    d = (await buyer[0].get("/api/v1/catalog/agents/support-triage")).json()
    perms = {p["capability"]: p for p in d["manifest"]["permissions"]}
    assert perms["tool:helpdesk.list_tickets"]["title"] == "Read your support tickets"
    assert perms["llm:mock"]["kind"] == "llm" and perms["llm:mock"]["risk"] == "low"
    assert perms["input:ask"]["title"] == "Ask you questions and wait for your answer"
    assert all(p["title"] and p["description"] and p["risk"] for p in perms.values())
    assert d["manifest"]["modes"] == ["ready_to_use", "configurable"]
    assert d["versions"][0]["version"] == "0.1.0" and d["publisher_name"] == "dev"
    await h.install(buyer, "support-triage")
    d = (await buyer[0].get("/api/v1/catalog/agents/support-triage")).json()
    assert d["installed"] is True
    other, _ = await h.signup("c@example.com")
    assert (await other.get("/api/v1/catalog/agents/support-triage")).json()["installed"] is False


async def test_categories_and_tools(client: httpx.AsyncClient, h) -> None:  # type: ignore[no-untyped-def]
    await _seed_agents(h)
    buyer, _ = await h.signup("b@example.com")
    cats = {
        c["id"]: c["agent_count"]
        for c in (await buyer.get("/api/v1/catalog/categories")).json()["items"]
    }
    assert cats["support"] == 2 and cats["pricing"] == 1 and cats["finance"] == 0
    tools = (await buyer.get("/api/v1/tools")).json()["items"]
    reply = next(t for t in tools if t["name"] == "helpdesk.reply_ticket")
    assert reply == {
        "name": "helpdesk.reply_ticket",
        "title": "Reply to support tickets",
        "description": "Post a reply to a ticket and change its status.",
        "risk": "medium",
        "side_effect": True,
        "connector": "helpdesk",
    }
    assert (await client.get("/api/v1/tools")).status_code == 401
