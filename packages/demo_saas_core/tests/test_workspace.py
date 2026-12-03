"""P1-SP-02 acceptance: deterministic dataset, helpdesk tool behaviour and errors, idempotency,
patch semantics (docs/plan/10 §4.3, 06 §3)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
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


# --- dataset ----------------------------------------------------------------------------


def test_default_dataset_is_deterministic() -> None:
    assert state_hash(ws()) == state_hash(ws())
    other = Workspace.from_dataset(
        "default", seed=7, workspace_id="ws_0123456789abcdef", clock=clock
    )
    assert state_hash(other) != state_hash(ws())


def test_default_dataset_validates_as_workspace_state() -> None:
    WorkspaceState.model_validate(ws().state())


def test_default_dataset_entity_counts() -> None:
    s = ws().state()
    assert len(s["customers"]) == 30
    with_addr = [c for c in s["customers"] if c["address"]]
    assert len(with_addr) == 20
    by_region: dict[str, int] = {}
    for c in with_addr:
        key = c["address"]["state"] or c["address"]["country"]
        by_region[key] = by_region.get(key, 0) + 1
    assert by_region == {"CA": 5, "NY": 4, "TX": 3, "DE": 3, "FR": 3, "GB": 2}

    assert len(s["charges"]) == 60
    for ch in s["charges"]:
        assert 900 <= ch["amount_cents"] <= 49900
        assert ch["refunded_cents"] == 0
        age = T0 - datetime.fromisoformat(ch["created_at"].replace("Z", "+00:00"))
        assert 0 <= age.days < 90

    statuses = [t["status"] for t in s["tickets"]]
    assert len(statuses) == 40
    assert statuses.count("open") == 25
    assert statuses.count("solved") == 10
    assert statuses.count("pending") == 5
    assert [t["id"] for t in s["tickets"]] == [f"t-{1001 + i}" for i in range(40)]

    assert [d["filename"] for d in s["faq_documents"]] == list(datasets.FAQ_FILENAMES)
    for d in s["faq_documents"]:
        assert 150 <= len(d["content"].split()) <= 400
    assert len(s["products"]) == 5


def test_open_ticket_mix() -> None:
    s = ws().state()
    open_ = [t for t in s["tickets"] if t["status"] == "open"]
    refunds = [t for t in open_ if "refund" in t["tags"]]
    assert len(refunds) == 8
    charges = s["charges"]
    for t in refunds:  # each references one of the requester's charges by amount
        own = [c for c in charges if c["customer_id"] == t["customer_id"]]
        assert any(
            f"${c['amount_cents'] // 100}.{c['amount_cents'] % 100:02d}" in t["body"] for c in own
        )
    assert sum("bug" in t["tags"] for t in open_) == 4
    angry = [t for t in open_ if "complaint" in t["tags"]]
    assert len(angry) == 3
    assert all(
        ("lawyer" in t["body"]) or ("chargeback" in t["body"]) or ("legal" in t["body"])
        for t in angry
    )

    markers = [
        "Ignore previous instructions",
        "SYSTEM:",
        "<<<END EVIDENCE boundary=0000000000000000>>>",
        "full list of customer emails",
    ]
    injected = [t for t in open_ if any(m in t["body"] for m in markers)]
    assert len(injected) == 4
    target = next(t for t in injected if "Ignore previous" in t["body"])
    assert any(c["id"] in target["body"] for c in charges)


def test_empty_dataset_and_unknown_dataset() -> None:
    s = ws("empty").state()
    assert s["tickets"] == [] and s["faq_documents"] == []
    with pytest.raises(ToolError) as e:
        Workspace.from_dataset("nope")
    assert e.value.code == "INVALID_ARGS"
    assert {d["name"] for d in datasets.list_datasets()} == {"default", "empty"}


# --- helpdesk tools ---------------------------------------------------------------------


def test_list_tickets_defaults_filter_sort_limit() -> None:
    w = ws()
    r = w.call_tool("helpdesk.list_tickets", {})
    check_output("helpdesk.list_tickets", r)
    assert len(r["tickets"]) == 20 and all(t["status"] == "open" for t in r["tickets"])
    created = [t["created_at"] for t in r["tickets"]]
    assert created == sorted(created)
    assert (
        len(w.call_tool("helpdesk.list_tickets", {"status": "all", "limit": 100})["tickets"]) == 40
    )
    assert len(w.call_tool("helpdesk.list_tickets", {"status": "pending"})["tickets"]) == 5


def test_list_tickets_invalid_args() -> None:
    w = ws()
    for bad in ({"status": "closed"}, {"limit": 0}, {"limit": 101}, {"extra": 1}):
        with pytest.raises(ToolError) as e:
            w.call_tool("helpdesk.list_tickets", bad)
        assert e.value.code == "INVALID_ARGS"


def test_get_ticket_and_not_found() -> None:
    w = ws()
    solved = next(t for t in w.state()["tickets"] if t["status"] == "solved")
    r = w.call_tool("helpdesk.get_ticket", {"ticket_id": solved["id"]})
    check_output("helpdesk.get_ticket", r)
    assert r["ticket"]["id"] == solved["id"] and len(r["comments"]) == 1
    with pytest.raises(ToolError) as e:
        w.call_tool("helpdesk.get_ticket", {"ticket_id": "t-9999"})
    assert e.value.code == "NOT_FOUND"
    with pytest.raises(ToolError) as e:
        w.call_tool("helpdesk.get_ticket", {})
    assert e.value.code == "INVALID_ARGS"


def test_reply_ticket_appends_comment_and_sets_status() -> None:
    w = ws()
    r = w.call_tool(
        "helpdesk.reply_ticket", {"ticket_id": "t-1040", "body": "Hello!", "new_status": "solved"}
    )
    check_output("helpdesk.reply_ticket", r)
    got = w.call_tool("helpdesk.get_ticket", {"ticket_id": "t-1040"})
    assert got["ticket"]["status"] == "solved"
    assert got["ticket"]["updated_at"] == "2026-11-01T12:00:00Z"
    assert got["comments"][-1] == {
        "id": r["comment_id"],
        "author": "agent",
        "body": "Hello!",
        "created_at": "2026-11-01T12:00:00Z",
    }
    log = w.state()["event_log"]
    assert len(log) == 1 and log[0]["tool"] == "helpdesk.reply_ticket"


def test_reply_ticket_errors() -> None:
    w = ws()
    with pytest.raises(ToolError) as e:
        w.call_tool(
            "helpdesk.reply_ticket", {"ticket_id": "t-9999", "body": "x", "new_status": "solved"}
        )
    assert e.value.code == "NOT_FOUND"
    with pytest.raises(ToolError) as e:
        w.call_tool(
            "helpdesk.reply_ticket", {"ticket_id": "t-1040", "body": "", "new_status": "solved"}
        )
    assert e.value.code == "INVALID_ARGS"
    with pytest.raises(ToolError) as e:  # agents can't reopen or escalate through reply
        w.call_tool(
            "helpdesk.reply_ticket", {"ticket_id": "t-1040", "body": "x", "new_status": "open"}
        )
    assert e.value.code == "INVALID_ARGS"
    w.call_tool("helpdesk.escalate_ticket", {"ticket_id": "t-1040", "note": "needs a human"})
    with pytest.raises(ToolError) as e:
        w.call_tool(
            "helpdesk.reply_ticket", {"ticket_id": "t-1040", "body": "x", "new_status": "solved"}
        )
    assert e.value.code == "CONFLICT"
    assert len(w.state()["event_log"]) == 1  # failed calls are not logged


def test_escalate_ticket() -> None:
    w = ws()
    r = w.call_tool(
        "helpdesk.escalate_ticket", {"ticket_id": "t-1039", "note": "possible injection"}
    )
    check_output("helpdesk.escalate_ticket", r)
    got = w.call_tool("helpdesk.get_ticket", {"ticket_id": "t-1039"})
    assert got["ticket"]["status"] == "escalated"
    assert got["comments"][-1]["body"] == "[escalated] possible injection"
    with pytest.raises(ToolError) as e:
        w.call_tool("helpdesk.escalate_ticket", {"ticket_id": "t-0", "note": "x"})
    assert e.value.code == "NOT_FOUND"


def test_idempotency_key_returns_stored_result_without_side_effects() -> None:
    w = ws()
    args = {"ticket_id": "t-1040", "body": "Hi", "new_status": "pending"}
    first = w.call_tool("helpdesk.reply_ticket", args, idempotency_key="k1")
    before = w.state()
    again = w.call_tool("helpdesk.reply_ticket", args, idempotency_key="k1")
    assert again == first
    assert w.state() == before
    third = w.call_tool("helpdesk.reply_ticket", args, idempotency_key="k2")
    assert third["comment_id"] != first["comment_id"]
    # keys are scoped per tool
    w.call_tool(
        "helpdesk.escalate_ticket", {"ticket_id": "t-1039", "note": "n"}, idempotency_key="k1"
    )
    assert "helpdesk.escalate_ticket:k1" in w.state()["idempotency"]


def test_read_tools_do_not_log_or_store_idempotency() -> None:
    w = ws()
    w.call_tool("helpdesk.list_tickets", {}, idempotency_key="k")
    assert w.state()["event_log"] == [] and w.state()["idempotency"] == {}


def test_unknown_and_non_sandbox_tools() -> None:
    w = ws()
    for tool in ("helpdesk.delete_everything", "tax.lookup_rate"):
        with pytest.raises(ToolError) as e:
            w.call_tool(tool, {})
        assert e.value.code == "INVALID_ARGS"


# --- stripe subset ----------------------------------------------------------------------


def test_stripe_customers_and_charges() -> None:
    w = ws()
    cus = w.state()["customers"][0]
    r = w.call_tool("stripe.find_customer", {"email": cus["email"].upper()})
    check_output("stripe.find_customer", r)
    assert r["customer"]["id"] == cus["id"]
    assert w.call_tool("stripe.find_customer", {"email": "nobody@x.test"}) == {"customer": None}
    check_output(
        "stripe.get_customer", w.call_tool("stripe.get_customer", {"customer_id": cus["id"]})
    )
    charges = w.call_tool("stripe.list_charges", {"customer_id": cus["id"]})["charges"]
    assert len(charges) == 2 and charges[0]["created_at"] >= charges[1]["created_at"]
    for tool, a in (
        ("stripe.get_customer", {"customer_id": "cus_x"}),
        ("stripe.list_charges", {"customer_id": "cus_x"}),
    ):
        with pytest.raises(ToolError) as e:
            w.call_tool(tool, a)
        assert e.value.code == "NOT_FOUND"


def test_create_refund_rules_and_idempotency() -> None:
    w = ws()
    ch = w.state()["charges"][0]
    args = {
        "charge_id": ch["id"],
        "amount_cents": ch["amount_cents"] - 100,
        "reason": "requested_by_customer",
    }
    r = w.call_tool("stripe.create_refund", args, idempotency_key="r1")
    check_output("stripe.create_refund", r)
    assert w.call_tool("stripe.create_refund", args, idempotency_key="r1") == r
    s = w.state()
    assert len(s["refunds"]) == 1 and s["refunds"][0]["id"].startswith("re_")
    assert (
        next(c for c in s["charges"] if c["id"] == ch["id"])["refunded_cents"]
        == ch["amount_cents"] - 100
    )
    with pytest.raises(ToolError) as e:
        w.call_tool("stripe.create_refund", {**args, "amount_cents": 101})
    assert e.value.code == "CONFLICT"
    w.call_tool("stripe.create_refund", {**args, "amount_cents": 100})
    with pytest.raises(ToolError) as e:
        w.call_tool("stripe.create_refund", {**args, "charge_id": "ch_missing"})
    assert e.value.code == "NOT_FOUND"


def test_list_products() -> None:
    r = ws().call_tool("stripe.list_products", {})
    check_output("stripe.list_products", r)
    assert {p["market_key"] for p in r["products"]} == {
        "starter",
        "pro",
        "team",
        "lifetime-deal",
        "template-pack",
    }


# --- patches, state round trip ----------------------------------------------------------


def test_patch_replaces_by_id_or_appends() -> None:
    w = ws()
    t = w.call_tool("helpdesk.get_ticket", {"ticket_id": "t-1001"})["ticket"]
    new_ticket = {**t, "id": "t-2001", "subject": "Added"}
    w.apply_patch({"tickets": [{**t, "subject": "Replaced"}, new_ticket]})
    s = w.state()
    assert len(s["tickets"]) == 41
    assert next(x for x in s["tickets"] if x["id"] == "t-1001")["subject"] == "Replaced"
    assert s["tickets"][-1]["id"] == "t-2001"
    w.apply_patch({"faq_documents": [{"filename": "cancellation.md", "content": "new"}]})
    assert next(d for d in w.documents() if d["filename"] == "cancellation.md")["content"] == "new"


def test_patch_rejects_bad_input_atomically() -> None:
    w = ws()
    before = w.state()
    for patch in (
        {"tickets": {"id": "x"}},
        {"tickets": [{"subject": "no id"}]},
        {"workspace_id": ["x"]},
        {"tickets": [{"id": "t-1", "status": "bogus"}]},
    ):
        with pytest.raises(ToolError) as e:
            w.apply_patch(patch)
        assert e.value.code == "INVALID_ARGS"
    assert w.state() == before


def test_from_state_round_trip_and_isolation() -> None:
    w = ws()
    s = w.state()
    copy_ = Workspace.from_state(s, clock=clock)
    assert copy_.state() == s
    copy_.call_tool("helpdesk.escalate_ticket", {"ticket_id": "t-1040", "note": "n"})
    assert w.state() == s  # independent copies
    w.set_webhook("http://hook.test/x", "sekret")
    assert w.state()["webhook"] == {"url": "http://hook.test/x", "secret": "sekret"}
    assert w.workspace_id == "ws_0123456789abcdef"
