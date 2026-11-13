"""demo-saas HTTP API (P1-SP-03 acceptance; docs/plan/06 §3.4)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from am_demo_saas.app import create_app, ui_signature
from am_demo_saas.settings import Settings
from fastapi.testclient import TestClient

TOKEN = "test-internal-token-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _settings(tmp_path: Path, **kw: Any) -> Settings:
    return Settings(data_dir=str(tmp_path), internal_token=TOKEN, **kw)


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    return TestClient(create_app(_settings(tmp_path)), headers=AUTH)


def _create(client: TestClient, **body: Any) -> str:
    r = client.post("/admin/v1/workspaces", json=body or {})
    assert r.status_code == 201, r.text
    ws_id: str = r.json()["workspace_id"]
    return ws_id


def _state(client: TestClient, ws: str) -> dict[str, Any]:
    r = client.get(f"/admin/v1/workspaces/{ws}/state")
    assert r.status_code == 200, r.text
    data: dict[str, Any] = r.json()
    return data


def _tool(client: TestClient, ws: str, tool: str, args: dict[str, Any], key: str | None = None):
    body: dict[str, Any] = {"args": args}
    if key:
        body["idempotency_key"] = key
    return client.post(f"/tools/v1/{ws}/{tool}", json=body)


# --- auth ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/admin/v1/workspaces"),
        ("GET", "/admin/v1/datasets"),
        ("POST", "/tools/v1/ws_0123456789abcdef/helpdesk.list_tickets"),
    ],
)
def test_admin_and_tools_need_the_service_token(tmp_path: Path, method: str, path: str) -> None:
    c = TestClient(create_app(_settings(tmp_path)))
    r = c.request(method, path, json={"args": {}})
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHENTICATED"
    r = c.request(method, path, json={"args": {}}, headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


# --- admin --------------------------------------------------------------------------------


def test_create_from_dataset_and_read_state(client: TestClient) -> None:
    ws = _create(client)
    assert ws.startswith("ws_") and len(ws) == 19
    state = _state(client, ws)
    assert state["workspace_id"] == ws
    assert state["dataset"] == "default"
    assert len(state["tickets"]) == 40
    assert len(state["customers"]) == 30
    assert len(state["faq_documents"]) == 6


def test_create_with_patch_appends_and_replaces(client: TestClient) -> None:
    base = _state(client, _create(client))
    t = dict(base["tickets"][0], subject="Patched subject")
    new = dict(base["tickets"][0], id="t-9001", subject="Brand new")
    ws = _create(client, dataset="default", patch={"tickets": [t, new]})
    tickets = {x["id"]: x for x in _state(client, ws)["tickets"]}
    assert tickets[t["id"]]["subject"] == "Patched subject"
    assert tickets["t-9001"]["subject"] == "Brand new"
    assert len(tickets) == 41


def test_create_with_exact_state_and_conflict(client: TestClient) -> None:
    state = _state(client, _create(client))
    state["workspace_id"] = "ws_00000000000000aa"
    state["tickets"] = state["tickets"][:2]
    ws = _create(client, state=state)
    assert ws == "ws_00000000000000aa"
    assert len(_state(client, ws)["tickets"]) == 2
    r = client.post("/admin/v1/workspaces", json={"state": state})
    assert r.status_code == 409


def test_create_errors(client: TestClient) -> None:
    r = client.post("/admin/v1/workspaces", json={"dataset": "nope"})
    assert r.status_code == 422
    r = client.post("/admin/v1/workspaces", json={"patch": {"bogus": []}})
    assert r.status_code == 422


def test_put_state_reset_and_delete(client: TestClient) -> None:
    ws = _create(client)
    state = _state(client, ws)
    state["tickets"] = []
    assert client.put(f"/admin/v1/workspaces/{ws}/state", json=state).status_code == 204
    assert _state(client, ws)["tickets"] == []

    other = dict(state, workspace_id="ws_00000000000000bb")
    r = client.put(f"/admin/v1/workspaces/{ws}/state", json=other)
    assert r.status_code == 422

    assert client.post(f"/admin/v1/workspaces/{ws}/reset", json={}).status_code == 204
    after = _state(client, ws)
    assert after["workspace_id"] == ws and len(after["tickets"]) == 40

    assert client.delete(f"/admin/v1/workspaces/{ws}").status_code == 204
    r = client.get(f"/admin/v1/workspaces/{ws}/state")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "WORKSPACE_NOT_FOUND"
    assert client.delete(f"/admin/v1/workspaces/{ws}").status_code == 404


@pytest.mark.parametrize("bad", ["ws_0000000000000000", "WS_0123456789ABCDEF", "ws_ZZ"])
def test_unknown_or_malformed_workspace_is_404(client: TestClient, bad: str) -> None:
    r = client.get(f"/admin/v1/workspaces/{bad}/state")
    assert r.status_code == 404
    r = _tool(client, bad, "helpdesk.list_tickets", {})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "WORKSPACE_NOT_FOUND"


def test_datasets_and_documents(client: TestClient) -> None:
    items = client.get("/admin/v1/datasets").json()["items"]
    assert "default" in [i["name"] for i in items]
    docs = client.get("/admin/v1/datasets/default/documents").json()["documents"]
    assert {d["filename"] for d in docs} >= {"password-reset.md", "api-limits.md"}
    assert client.get("/admin/v1/datasets/nope/documents").status_code == 404


# --- tools --------------------------------------------------------------------------------


def test_tool_reads_and_mutations(client: TestClient) -> None:
    ws = _create(client)
    r = _tool(client, ws, "helpdesk.list_tickets", {"status": "open", "limit": 3})
    assert r.status_code == 200
    tickets = r.json()["result"]["tickets"]
    assert [t["id"] for t in tickets] == ["t-1001", "t-1002", "t-1003"]

    r = _tool(
        client,
        ws,
        "helpdesk.reply_ticket",
        {"ticket_id": "t-1001", "body": "Hello!", "new_status": "solved"},
    )
    assert r.status_code == 200, r.text
    state = _state(client, ws)
    assert next(t for t in state["tickets"] if t["id"] == "t-1001")["status"] == "solved"
    assert any(c["body"] == "Hello!" for c in state["ticket_comments"])
    assert state["event_log"][-1]["tool"] == "helpdesk.reply_ticket"


def test_tool_errors_map_to_tool_error(client: TestClient) -> None:
    ws = _create(client)
    r = _tool(client, ws, "helpdesk.get_ticket", {"ticket_id": "t-0"})
    assert r.status_code == 404
    err = r.json()["error"]
    assert err["code"] == "TOOL_ERROR" and err["details"]["tool_code"] == "NOT_FOUND"

    r = _tool(client, ws, "helpdesk.reply_ticket", {"ticket_id": "t-1001"})
    assert r.status_code == 422
    assert r.json()["error"]["details"]["tool_code"] == "INVALID_ARGS"

    _tool(client, ws, "helpdesk.escalate_ticket", {"ticket_id": "t-1002", "note": "human"})
    r = _tool(
        client,
        ws,
        "helpdesk.reply_ticket",
        {"ticket_id": "t-1002", "body": "x", "new_status": "solved"},
    )
    assert r.status_code == 422
    assert r.json()["error"]["details"]["tool_code"] == "CONFLICT"

    r = _tool(client, ws, "tax.lookup_rate", {"country": "US"})
    assert r.status_code == 422  # tax.* is not served by demo-saas (06 §3.3)


def test_failed_tool_call_leaves_state_untouched(client: TestClient) -> None:
    ws = _create(client)
    before = _state(client, ws)
    _tool(client, ws, "helpdesk.get_ticket", {"ticket_id": "t-0"})
    assert _state(client, ws) == before


def test_idempotency_key_returns_stored_result(client: TestClient) -> None:
    ws = _create(client)
    charge = _state(client, ws)["charges"][0]
    args = {"charge_id": charge["id"], "amount_cents": 100, "reason": "requested_by_customer"}
    first = _tool(client, ws, "stripe.create_refund", args, key="k1").json()["result"]
    second = _tool(client, ws, "stripe.create_refund", args, key="k1").json()["result"]
    assert first == second
    state = _state(client, ws)
    assert len(state["refunds"]) == 1
    assert next(c for c in state["charges"] if c["id"] == charge["id"])["refunded_cents"] == 100


async def test_concurrent_tool_calls_are_serialised(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://t", headers=AUTH) as c:
        ws = (await c.post("/admin/v1/workspaces", json={})).json()["workspace_id"]
        state = (await c.get(f"/admin/v1/workspaces/{ws}/state")).json()
        charge = state["charges"][0]
        part = charge["amount_cents"] // 4
        assert part >= 1

        async def refund() -> int:
            r = await c.post(
                f"/tools/v1/{ws}/stripe.create_refund",
                json={
                    "args": {"charge_id": charge["id"], "amount_cents": part, "reason": "duplicate"}
                },
            )
            return r.status_code

        codes = await asyncio.gather(*(refund() for _ in range(10)))
        state = (await c.get(f"/admin/v1/workspaces/{ws}/state")).json()
    # Exactly floor(amount / part) refunds fit; a lost update would let more through.
    fit = charge["amount_cents"] // part
    assert codes.count(200) == fit
    assert codes.count(422) == 10 - fit
    refunded = next(x for x in state["charges"] if x["id"] == charge["id"])["refunded_cents"]
    assert refunded == fit * part
    assert len(state["refunds"]) == fit


# --- persistence --------------------------------------------------------------------------


def test_state_persists_across_restart(tmp_path: Path) -> None:
    c1 = TestClient(create_app(_settings(tmp_path)), headers=AUTH)
    ws = _create(c1)
    _tool(
        c1,
        ws,
        "helpdesk.reply_ticket",
        {"ticket_id": "t-1003", "body": "Persisted", "new_status": "pending"},
    )
    path = tmp_path / "demo-saas" / f"{ws}.json"
    assert path.exists()
    assert not list(path.parent.glob("*.tmp-*"))

    c2 = TestClient(create_app(_settings(tmp_path)), headers=AUTH)  # a fresh process
    state = _state(c2, ws)
    assert any(c["body"] == "Persisted" for c in state["ticket_comments"])


# --- simulate + webhook -------------------------------------------------------------------


@respx.mock
def test_simulate_new_ticket_delivers_signed_webhook(client: TestClient) -> None:
    ws = _create(client)
    customer = _state(client, ws)["customers"][0]
    route = respx.post("http://hooks.test/in").mock(return_value=httpx.Response(202))
    r = client.put(
        f"/admin/v1/workspaces/{ws}/webhook", json={"url": "http://hooks.test/in", "secret": "s3"}
    )
    assert r.status_code == 204

    r = client.post(
        f"/admin/v1/workspaces/{ws}/simulate/new-ticket",
        json={"subject": "Help", "body": "Broken", "requester_email": customer["email"].upper()},
    )
    assert r.status_code == 201, r.text
    ticket = r.json()["ticket"]
    assert ticket["id"] == "t-1041"
    assert ticket["status"] == "open"
    assert ticket["customer_id"] == customer["id"]
    assert ticket["requester_name"] == customer["name"]

    assert route.called
    req = route.calls.last.request
    payload = json.loads(req.content)
    assert payload == {"type": "ticket.created", "workspace_id": ws, "ticket": ticket}
    expected = hmac.new(b"s3", req.content, hashlib.sha256).hexdigest()
    assert req.headers["X-AM-Signature"] == f"sha256={expected}"


@respx.mock
def test_webhook_failure_is_not_fatal(client: TestClient) -> None:
    ws = _create(client)
    route = respx.post("http://hooks.test/down").mock(side_effect=httpx.ConnectError("down"))
    client.put(
        f"/admin/v1/workspaces/{ws}/webhook", json={"url": "http://hooks.test/down", "secret": "s"}
    )
    r = client.post(
        f"/admin/v1/workspaces/{ws}/simulate/new-ticket",
        json={"subject": "a", "body": "b", "requester_email": "x@example.com"},
    )
    assert r.status_code == 201
    assert route.call_count == 1  # not retried
    assert r.json()["ticket"]["customer_id"] is None


# --- UI -----------------------------------------------------------------------------------


def test_ui_shows_reply_posted_by_a_tool_call_and_refreshes(client: TestClient) -> None:
    ws = _create(client)
    _tool(
        client,
        ws,
        "helpdesk.reply_ticket",
        {"ticket_id": "t-1001", "body": "Reply from the agent", "new_status": "solved"},
    )
    r = client.get(f"/ui/workspaces/{ws}", headers={})
    assert r.status_code == 200
    html = r.text
    assert '<meta http-equiv="refresh" content="5">' in html
    assert "Reply from the agent" in html
    for label in (
        "Tickets",
        "Customers &amp; Charges &amp; Refunds",
        "Products &amp; Prices",
        "Invoices",
        "Event log",
    ):
        assert label in html
    events = client.get(f"/ui/workspaces/{ws}?tab=events").text
    assert "helpdesk.reply_ticket" in events


@pytest.mark.parametrize("tab", ["customers", "products", "invoices", "events", "bogus"])
def test_ui_tabs_render(client: TestClient, tab: str) -> None:
    ws = _create(client)
    assert client.get(f"/ui/workspaces/{ws}?tab={tab}").status_code == 200


def test_ui_escapes_ticket_text(client: TestClient) -> None:
    ws = _create(client)
    client.post(
        f"/admin/v1/workspaces/{ws}/simulate/new-ticket",
        json={
            "subject": "<script>alert(1)</script>",
            "body": "<img src=x onerror=1>",
            "requester_email": "a@b.c",
        },
    )
    html = client.get(f"/ui/workspaces/{ws}").text
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
    assert "<img src=x" not in html


def test_ui_new_ticket_form_creates_and_redirects(client: TestClient) -> None:
    ws = _create(client)
    r = client.post(
        f"/ui/workspaces/{ws}/new-ticket",
        content="subject=Form+ticket&body=From+the+UI&requester_email=ui%40example.com",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"] == f"../{ws}"
    assert any(t["subject"] == "Form ticket" for t in _state(client, ws)["tickets"])
    r = client.post(
        f"/ui/workspaces/{ws}/new-ticket",
        content="subject=x",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert r.status_code == 422


def test_ui_unknown_workspace_is_404(client: TestClient) -> None:
    assert client.get("/ui/workspaces/ws_0000000000000000").status_code == 404


def test_ui_requires_signature_in_staging(tmp_path: Path) -> None:
    app = create_app(_settings(tmp_path, env="staging"))
    c = TestClient(app, headers=AUTH)
    ws = _create(c)
    assert c.get(f"/ui/workspaces/{ws}").status_code == 403
    assert c.get(f"/ui/workspaces/{ws}?sig=bad").status_code == 403
    sig = ui_signature(ws, TOKEN)
    r = c.get(f"/ui/workspaces/{ws}?sig={sig}")
    assert r.status_code == 200
    assert f"sig={sig}" in r.text  # tab links and the form keep the signature


# --- P2-SP-03: the remaining sandbox tools over HTTP ----------------------------------------


def test_invoice_and_price_tools_over_http(client: TestClient) -> None:
    ws = _create(client)
    items = _tool(client, ws, "stripe.list_pending_invoice_items", {}).json()["result"]["items"]
    assert len(items) == 12
    cid = items[0]["customer_id"]
    draft = _tool(
        client,
        ws,
        "stripe.create_draft_invoice",
        {"customer_id": cid, "tax_rate_bps": 2000},
        "inv-1",
    )
    assert draft.status_code == 200, draft.text
    inv_id = draft.json()["result"]["invoice_id"]
    conflict = _tool(
        client, ws, "stripe.create_draft_invoice", {"customer_id": cid, "tax_rate_bps": 2000}
    )
    assert conflict.status_code == 422
    assert conflict.json()["error"]["details"]["tool_code"] == "CONFLICT"
    got = _tool(client, ws, "stripe._get_invoice", {"invoice_id": inv_id})
    assert got.status_code == 200 and got.json()["result"]["invoice"]["status"] == "draft"
    fin = _tool(client, ws, "stripe.finalize_invoice", {"invoice_id": inv_id})
    assert fin.json()["result"]["status"] == "open"
    missing = _tool(client, ws, "stripe.finalize_invoice", {"invoice_id": "in_nope"})
    assert missing.status_code == 404
    assert missing.json()["error"]["details"]["tool_code"] == "NOT_FOUND"

    html = client.get(f"/ui/workspaces/{ws}?tab=invoices").text
    assert inv_id in html and "open" in html

    prod = _state(client, ws)["products"][1]
    r = _tool(
        client,
        ws,
        "stripe.update_product_price",
        {"product_id": prod["id"], "new_unit_amount_cents": 3900},
        "p-1",
    )
    assert r.status_code == 200, r.text
    assert "39.00 USD" in client.get(f"/ui/workspaces/{ws}?tab=products").text
    s = _state(client, ws)
    assert [e["tool"] for e in s["event_log"]] == [
        "stripe.create_draft_invoice",
        "stripe.finalize_invoice",
        "stripe.update_product_price",
    ]


def test_market_and_sales_tools_over_http(client: TestClient) -> None:
    ws = _create(client)
    prod = _state(client, ws)["products"][0]
    s = _tool(client, ws, "stripe.sales_summary", {"product_id": prod["id"], "days": 7})
    assert s.status_code == 200 and len(s.json()["result"]["daily"]) == 7
    cp = _tool(client, ws, "market.competitor_prices", {"market_key": prod["market_key"]})
    assert len(cp.json()["result"]["observations"]) == 9
    rs = _tool(
        client, ws, "market.review_sentiment", {"market_key": prod["market_key"], "days": 90}
    )
    assert -1 <= rs.json()["result"]["score"] <= 1
    bad = _tool(client, ws, "market.review_sentiment", {"market_key": "nope"})
    assert bad.status_code == 404
