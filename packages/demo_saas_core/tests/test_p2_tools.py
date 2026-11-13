"""P2-SP-03: full `default` dataset (06 §3.2) and the remaining sandbox tools (06 §3.3)."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from statistics import mean
from typing import Any

import pytest
from am_contracts.demo_saas import WorkspaceState
from am_contracts.tools import ToolDescriptor
from demo_saas_core import ToolError, Workspace, datasets
from demo_saas_core._catalog import get_catalog
from jsonschema.validators import Draft202012Validator  # type: ignore[import-untyped]

T0 = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)


def clock() -> datetime:
    return T0


def ws(name: str = "default") -> Workspace:
    return Workspace.from_dataset(name, workspace_id="ws_0123456789abcdef", clock=clock)


def state_hash(w: Workspace) -> str:
    return hashlib.sha256(json.dumps(w.state(), sort_keys=True).encode()).hexdigest()


def check_output(tool: str, result: dict[str, Any]) -> None:
    desc: ToolDescriptor | None = get_catalog().get(tool)
    assert desc is not None
    Draft202012Validator(desc.output_schema).validate(result)


def _product(w: Workspace, name: str) -> dict[str, Any]:
    return next(p for p in w.state()["products"] if p["name"] == name)


def _err(w: Workspace, tool: str, args: dict[str, Any], code: str) -> None:
    with pytest.raises(ToolError) as e:
        w.call_tool(tool, args)
    assert e.value.code == code


# --- dataset counts ----------------------------------------------------------------------


def test_full_dataset_counts() -> None:
    s = ws().state()
    WorkspaceState.model_validate(s)
    products = s["products"]
    assert len(products) == 5

    sales = Counter(d["product_id"] for d in s["daily_sales"])
    assert set(sales.values()) == {90} and len(sales) == 5
    dates = sorted({d["date"] for d in s["daily_sales"]})
    assert len(dates) == 90 and dates[-1] < T0.date().isoformat()
    prices = {p["id"]: p["unit_amount_cents"] for p in s["prices"]}
    for d in s["daily_sales"]:
        prod = next(p for p in products if p["id"] == d["product_id"])
        assert d["revenue_cents"] == d["units"] * prices[prod["default_price_id"]]

    cp = s["competitor_prices"]
    assert len(cp) == 3 * 5 * 3
    assert Counter((o["market_key"], o["competitor"]) for o in cp) == {
        (p["market_key"], c): 3 for p in products for c in {o["competitor"] for o in cp}
    }
    assert len({o["competitor"] for o in cp}) == 3
    for o in cp:
        assert T0 - timedelta(days=30) <= datetime.fromisoformat(o["observed_at"]) <= T0

    assert len(s["reviews"]) == 50
    assert {r["market_key"] for r in s["reviews"]} == {p["market_key"] for p in products}

    items = s["pending_invoice_items"]
    assert len(items) == 12 and all(i["invoice_id"] is None for i in items)
    by_customer = Counter(i["customer_id"] for i in items)
    assert len(by_customer) == 6
    customers = {c["id"]: c for c in s["customers"]}
    regions = sorted(
        (customers[c]["address"] or {}).get("state")
        or (customers[c]["address"] or {}).get("country", "none")
        for c in by_customer
    )
    assert regions == ["CA", "DE", "GB", "NY", "none", "none"]
    assert s["invoices"] == []


def test_trends_and_sentiment_shape() -> None:
    w = ws()
    s = w.state()

    def halves(name: str) -> tuple[int, int]:
        pid = _product(w, name)["id"]
        units = [
            d["units"]
            for d in sorted(s["daily_sales"], key=lambda d: d["date"])
            if d["product_id"] == pid
        ]
        return sum(units[:45]), sum(units[45:])

    early, late = halves("Pro")
    assert late > early * 1.3  # trending up
    early, late = halves("Template Pack")
    assert late < early * 0.7  # trending down

    tp = [r for r in s["reviews"] if r["market_key"] == "template-pack"]
    assert mean(r["rating"] for r in tp) < 2.6
    assert sum("outdated" in r["text"].lower() for r in tp) > len(tp) / 2
    others = [r for r in s["reviews"] if r["market_key"] != "template-pack"]
    assert mean(r["rating"] for r in others) > 3.5


def test_p1_entities_unchanged_by_p2_data() -> None:
    # Scenarios and mock rules reference P1 ids; the P2 entities use their own RNG.
    s = ws().state()
    p1 = {k: s[k] for k in ("customers", "charges", "tickets", "products", "prices")}
    again = ws().state()
    assert p1 == {k: again[k] for k in p1}
    assert state_hash(ws()) == state_hash(ws())
    assert (
        s["customers"][0]["id"]
        == datasets.build("default", seed=42, workspace_id="ws_0123456789abcdef", created_at=T0)[
            "customers"
        ][0]["id"]
    )


# --- stripe.sales_summary ------------------------------------------------------------------


def test_sales_summary() -> None:
    w = ws()
    pid = _product(w, "Pro")["id"]
    r = w.call_tool("stripe.sales_summary", {"product_id": pid})
    check_output("stripe.sales_summary", r)
    assert r["days"] == 30 and len(r["daily"]) == 30
    assert r["units_sold"] == sum(d["units"] for d in r["daily"])
    assert r["revenue_cents"] == sum(d["revenue_cents"] for d in r["daily"])
    assert [d["date"] for d in r["daily"]] == sorted(d["date"] for d in r["daily"])
    full = w.call_tool("stripe.sales_summary", {"product_id": pid, "days": 90})
    assert len(full["daily"]) == 90 and full["daily"][-30:] == r["daily"]
    _err(w, "stripe.sales_summary", {"product_id": "prod_nope"}, "NOT_FOUND")
    _err(w, "stripe.sales_summary", {"product_id": pid, "days": 91}, "INVALID_ARGS")
    assert w.state()["event_log"] == []


# --- stripe.update_product_price ------------------------------------------------------------


def test_update_product_price() -> None:
    w = ws()
    prod = _product(w, "Pro")
    old_id = prod["default_price_id"]
    r = w.call_tool(
        "stripe.update_product_price",
        {"product_id": prod["id"], "new_unit_amount_cents": 3400},
        idempotency_key="price-1",
    )
    check_output("stripe.update_product_price", r)
    assert r["old_price_id"] == old_id and r["old_unit_amount_cents"] == 2900
    assert r["new_unit_amount_cents"] == 3400
    s = w.state()
    prices = {p["id"]: p for p in s["prices"]}
    assert prices[old_id]["active"] is False
    new = prices[r["new_price_id"]]
    assert (
        new["active"] and new["recurring_interval"] == "month" and new["unit_amount_cents"] == 3400
    )
    assert _product(w, "Pro")["default_price_id"] == r["new_price_id"]
    listed = next(
        p for p in w.call_tool("stripe.list_products", {})["products"] if p["id"] == prod["id"]
    )
    assert listed["default_price"]["unit_amount_cents"] == 3400
    assert s["event_log"][-1]["tool"] == "stripe.update_product_price"

    before = state_hash(w)
    again = w.call_tool(
        "stripe.update_product_price",
        {"product_id": prod["id"], "new_unit_amount_cents": 3400},
        idempotency_key="price-1",
    )
    assert again == r and state_hash(w) == before

    lifetime = _product(w, "Lifetime Deal")
    r2 = w.call_tool(
        "stripe.update_product_price",
        {"product_id": lifetime["id"], "new_unit_amount_cents": 24900},
    )
    assert {p["id"]: p for p in w.state()["prices"]}[r2["new_price_id"]][
        "recurring_interval"
    ] is None
    _err(
        w,
        "stripe.update_product_price",
        {"product_id": "prod_nope", "new_unit_amount_cents": 100},
        "NOT_FOUND",
    )
    _err(
        w,
        "stripe.update_product_price",
        {"product_id": prod["id"], "new_unit_amount_cents": 49},
        "INVALID_ARGS",
    )


# --- invoices -------------------------------------------------------------------------------


def test_list_pending_invoice_items() -> None:
    w = ws()
    r = w.call_tool("stripe.list_pending_invoice_items", {})
    check_output("stripe.list_pending_invoice_items", r)
    assert len(r["items"]) == 12
    cid = r["items"][0]["customer_id"]
    mine = w.call_tool("stripe.list_pending_invoice_items", {"customer_id": cid})["items"]
    assert len(mine) == 2 and {i["customer_id"] for i in mine} == {cid}
    assert len(w.call_tool("stripe.list_pending_invoice_items", {"limit": 5})["items"]) == 5
    assert (
        w.call_tool("stripe.list_pending_invoice_items", {"customer_id": "cus_unknown"})["items"]
        == []
    )


def test_draft_and_finalize_invoice() -> None:
    w = ws()
    items = w.call_tool("stripe.list_pending_invoice_items", {})["items"]
    cid = items[0]["customer_id"]
    mine = [i for i in items if i["customer_id"] == cid]
    subtotal = sum(i["amount_cents"] for i in mine)

    draft = w.call_tool(
        "stripe.create_draft_invoice",
        {"customer_id": cid, "tax_rate_bps": 725, "memo": "Thanks"},
        idempotency_key="inv-1",
    )
    check_output("stripe.create_draft_invoice", draft)
    assert draft["status"] == "draft" and draft["subtotal_cents"] == subtotal
    assert draft["tax_cents"] == (subtotal * 725 + 5000) // 10000
    assert draft["total_cents"] == subtotal + draft["tax_cents"]
    assert sorted(draft["item_ids"]) == sorted(i["id"] for i in mine)
    assert w.call_tool("stripe.list_pending_invoice_items", {"customer_id": cid})["items"] == []
    assert len(w.call_tool("stripe.list_pending_invoice_items", {})["items"]) == 10

    before = state_hash(w)
    assert (
        w.call_tool(
            "stripe.create_draft_invoice",
            {"customer_id": cid, "tax_rate_bps": 725, "memo": "Thanks"},
            idempotency_key="inv-1",
        )
        == draft
    )
    assert state_hash(w) == before
    _err(w, "stripe.create_draft_invoice", {"customer_id": cid, "tax_rate_bps": 725}, "CONFLICT")
    _err(w, "stripe.create_draft_invoice", {"customer_id": "cus_x", "tax_rate_bps": 0}, "NOT_FOUND")
    _err(
        w, "stripe.create_draft_invoice", {"customer_id": cid, "tax_rate_bps": 3001}, "INVALID_ARGS"
    )

    got = w.call_tool("stripe._get_invoice", {"invoice_id": draft["invoice_id"]})["invoice"]
    assert got["status"] == "draft" and got["memo"] == "Thanks" and got["tax_rate_bps"] == 725
    log_len = len(w.state()["event_log"])

    fin = w.call_tool(
        "stripe.finalize_invoice", {"invoice_id": draft["invoice_id"]}, idempotency_key="fin-1"
    )
    check_output("stripe.finalize_invoice", fin)
    assert fin == {
        "invoice_id": draft["invoice_id"],
        "status": "open",
        "total_cents": draft["total_cents"],
        "hosted_invoice_url": None,
    }
    assert (
        w.call_tool(
            "stripe.finalize_invoice", {"invoice_id": draft["invoice_id"]}, idempotency_key="fin-1"
        )
        == fin
    )
    _err(w, "stripe.finalize_invoice", {"invoice_id": draft["invoice_id"]}, "CONFLICT")
    _err(w, "stripe.finalize_invoice", {"invoice_id": "in_nope"}, "NOT_FOUND")
    inv = w.call_tool("stripe._get_invoice", {"invoice_id": draft["invoice_id"]})["invoice"]
    assert inv["status"] == "open" and inv["finalized_at"] == T0.isoformat().replace("+00:00", "Z")
    assert len(w.state()["event_log"]) == log_len + 1  # _get_invoice never logs
    WorkspaceState.model_validate(w.state())


def test_tax_rounds_half_up() -> None:
    w = ws()
    billed = {i["customer_id"] for i in w.state()["pending_invoice_items"]}
    cid = next(c["id"] for c in w.state()["customers"] if c["id"] not in billed)
    w.apply_patch(
        {
            "pending_invoice_items": [
                {
                    "id": "ii_half",
                    "customer_id": cid,
                    "description": "x",
                    "amount_cents": 50,
                    "created_at": T0.isoformat(),
                }
            ]
        }
    )
    r = w.call_tool("stripe.create_draft_invoice", {"customer_id": cid, "tax_rate_bps": 1000})
    assert r["subtotal_cents"] == 50 and r["tax_cents"] == 5  # 5.0
    w.apply_patch(
        {
            "pending_invoice_items": [
                {
                    "id": "ii_half2",
                    "customer_id": cid,
                    "description": "x",
                    "amount_cents": 25,
                    "created_at": T0.isoformat(),
                }
            ]
        }
    )
    r = w.call_tool("stripe.create_draft_invoice", {"customer_id": cid, "tax_rate_bps": 1000})
    assert r["tax_cents"] == 3  # 2.5 rounds up


def test_get_invoice_is_internal_only() -> None:
    w = ws()
    _err(w, "stripe._get_invoice", {"invoice_id": "in_nope"}, "NOT_FOUND")
    _err(w, "stripe._get_invoice", {}, "INVALID_ARGS")


# --- market ---------------------------------------------------------------------------------


def test_competitor_prices() -> None:
    w = ws()
    r = w.call_tool("market.competitor_prices", {"market_key": "pro"})
    check_output("market.competitor_prices", r)
    assert r["market_key"] == "pro" and len(r["observations"]) == 9
    stamps = [o["observed_at"] for o in r["observations"]]
    assert stamps == sorted(stamps)
    _err(w, "market.competitor_prices", {"market_key": "nope"}, "NOT_FOUND")


def test_review_sentiment() -> None:
    w = ws()
    r = w.call_tool("market.review_sentiment", {"market_key": "template-pack", "days": 90})
    check_output("market.review_sentiment", r)
    reviews = [x for x in w.state()["reviews"] if x["market_key"] == "template-pack"]
    assert r["sample_size"] == len(reviews)
    assert r["score"] == pytest.approx(round(mean((x["rating"] - 3) / 2 for x in reviews), 4))
    assert r["score"] < 0
    shortest = sorted({x["text"] for x in reviews}, key=lambda t: (len(t), t))[:5]
    assert r["highlights"] == shortest

    w.apply_patch(
        {
            "reviews": [
                {
                    "id": "rev_new",
                    "market_key": "pro",
                    "rating": 5,
                    "text": "Wow",
                    "created_at": (T0 - timedelta(days=1)).isoformat(),
                }
            ]
        }
    )
    recent = w.call_tool("market.review_sentiment", {"market_key": "pro", "days": 1})
    assert recent["sample_size"] >= 1 and "Wow" in recent["highlights"]
    later = Workspace.from_state(
        ws().state(), clock=lambda: datetime(2030, 1, 1, tzinfo=UTC)
    )  # every review is now outside the window
    assert later.call_tool("market.review_sentiment", {"market_key": "pro"}) == {
        "market_key": "pro",
        "score": 0.0,
        "sample_size": 0,
        "highlights": [],
    }
    _err(w, "market.review_sentiment", {"market_key": "nope"}, "NOT_FOUND")


def test_every_sandbox_catalog_tool_has_a_handler() -> None:
    from demo_saas_core.workspace import _HANDLERS, SANDBOX_CONNECTORS

    sandbox = {t.name for t in get_catalog().tools if t.connector in SANDBOX_CONNECTORS}
    assert sandbox <= set(_HANDLERS)
    assert clock() == T0
