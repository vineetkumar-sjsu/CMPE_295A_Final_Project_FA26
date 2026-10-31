"""Read-only HTML view of one workspace (06 §3.4 `GET /ui/workspaces/{id}`).

Server-rendered, no JavaScript framework: tabs are anchors (`?tab=`), and a meta refresh
reloads the page every 5 s so tool calls show up without user action. Every value is
HTML-escaped, since tickets may contain hostile text (the injection tickets do).
"""

from __future__ import annotations

from html import escape
from typing import Any
from urllib.parse import quote

TABS = (
    ("tickets", "Tickets"),
    ("customers", "Customers & Charges & Refunds"),
    ("products", "Products & Prices"),
    ("invoices", "Invoices"),
    ("events", "Event log"),
)

_CSS = """
body{font:14px/1.45 system-ui,sans-serif;margin:0;color:#1f2328;background:#f6f8fa}
header{background:#24292f;color:#fff;padding:10px 20px}
header h1{font-size:16px;margin:0}header small{opacity:.75}
nav{display:flex;gap:4px;padding:8px 20px 0;background:#eaeef2;flex-wrap:wrap}
nav a{padding:6px 12px;border-radius:6px 6px 0 0;text-decoration:none;color:#1f2328}
nav a[aria-current=page]{background:#fff;font-weight:600}
main{background:#fff;padding:16px 20px;min-height:60vh}
table{border-collapse:collapse;width:100%;margin-bottom:16px}
th,td{border-bottom:1px solid #d0d7de;padding:6px 8px;text-align:left;vertical-align:top}
th{background:#f6f8fa}
.status{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;background:#ddf4ff}
.status-escalated{background:#ffebe9}.status-solved{background:#dafbe1}
.status-pending{background:#fff8c5}
.comment{margin:4px 0 0 0;padding:6px 8px;border-left:3px solid #d0d7de;white-space:pre-wrap}
.comment.agent{border-color:#0969da;background:#f0f6ff}
.body{white-space:pre-wrap}
details{margin:12px 0}form label{display:block;margin:6px 0 2px}
form input,form textarea{width:100%;max-width:520px;padding:4px}
button{margin-top:8px;padding:6px 14px}
"""


def _e(v: Any) -> str:
    return escape("" if v is None else str(v))


def _money(cents: Any, currency: str = "usd") -> str:
    if cents is None:
        return ""
    return f"{int(cents) / 100:,.2f} {currency.upper()}"


def _table(headers: list[str], rows: list[list[str]], empty: str) -> str:
    if not rows:
        return f"<p><em>{_e(empty)}</em></p>"
    head = "".join(f"<th scope=col>{_e(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _tickets(state: dict[str, Any], workspace_id: str, sig: str | None) -> str:
    comments: dict[str, list[dict[str, Any]]] = {}
    for c in state["ticket_comments"]:
        comments.setdefault(c["ticket_id"], []).append(c)
    rows = []
    # Newest activity first, so replies posted by an agent are visible at the top.
    for t in sorted(state["tickets"], key=lambda t: t["updated_at"], reverse=True):
        thread = "".join(
            f'<div class="comment {_e(c["author"])}"><strong>{_e(c["author"])}</strong> '
            f"<small>{_e(c['created_at'])}</small><br>{_e(c['body'])}</div>"
            for c in sorted(comments.get(t["id"], []), key=lambda c: c["created_at"])
        )
        rows.append(
            [
                _e(t["id"]),
                f'<span class="status status-{_e(t["status"])}">{_e(t["status"])}</span>',
                _e(t["priority"]),
                f"<strong>{_e(t['subject'])}</strong><div class=body>{_e(t['body'])}</div>{thread}",
                f"{_e(t['requester_name'])}<br><small>{_e(t['requester_email'])}</small>",
                _e(t["updated_at"]),
            ]
        )
    action = f"{quote(workspace_id)}/new-ticket" + (f"?sig={quote(sig)}" if sig else "")
    form = f"""
<details><summary>Simulate a new ticket</summary>
<form method=post action="{action}">
<label for=subject>Subject</label><input id=subject name=subject required>
<label for=body>Body</label><textarea id=body name=body rows=4 required></textarea>
<label for=requester_email>Requester email</label>
<input id=requester_email name=requester_email type=email required>
<label for=requester_name>Requester name</label><input id=requester_name name=requester_name>
<button type=submit>Create ticket</button>
</form></details>"""
    return form + _table(
        ["ID", "Status", "Priority", "Ticket", "Requester", "Updated"], rows, "No tickets."
    )


def _customers(state: dict[str, Any]) -> str:
    cust_rows = []
    for c in state["customers"]:
        a = c.get("address") or {}
        where = ", ".join(str(a[k]) for k in ("postal_code", "state", "country") if a.get(k))
        cust_rows.append([_e(c["id"]), _e(c["name"]), _e(c["email"]), _e(where)])
    charge_rows = [
        [
            _e(ch["id"]),
            _e(ch["customer_id"]),
            _e(_money(ch["amount_cents"], ch.get("currency", "usd"))),
            _e(_money(ch.get("refunded_cents", 0), ch.get("currency", "usd"))),
            _e(ch.get("description", "")),
            _e(ch["created_at"]),
        ]
        for ch in sorted(state["charges"], key=lambda ch: ch["created_at"], reverse=True)
    ]
    refund_rows = [
        [
            _e(r["id"]),
            _e(r["charge_id"]),
            _e(_money(r["amount_cents"])),
            _e(r.get("reason", "")),
            _e(r["status"]),
            _e(r["created_at"]),
        ]
        for r in state["refunds"]
    ]
    return (
        "<h2>Customers</h2>"
        + _table(["ID", "Name", "Email", "Address"], cust_rows, "No customers.")
        + "<h2>Charges</h2>"
        + _table(
            ["ID", "Customer", "Amount", "Refunded", "Description", "Created"],
            charge_rows,
            "No charges.",
        )
        + "<h2>Refunds</h2>"
        + _table(
            ["ID", "Charge", "Amount", "Reason", "Status", "Created"], refund_rows, "No refunds."
        )
    )


def _products(state: dict[str, Any]) -> str:
    prod_rows = [
        [
            _e(p["id"]),
            _e(p["name"]),
            _e(p["market_key"]),
            "yes" if p["active"] else "no",
            _e(p.get("default_price_id")),
        ]
        for p in state["products"]
    ]
    price_rows = [
        [
            _e(p["id"]),
            _e(p["product_id"]),
            _e(_money(p["unit_amount_cents"])),
            _e(p.get("recurring_interval") or "one-time"),
            "yes" if p["active"] else "no",
            _e(p["created_at"]),
        ]
        for p in state["prices"]
    ]
    return (
        "<h2>Products</h2>"
        + _table(["ID", "Name", "Market key", "Active", "Default price"], prod_rows, "None.")
        + "<h2>Prices</h2>"
        + _table(["ID", "Product", "Amount", "Interval", "Active", "Created"], price_rows, "None.")
    )


def _invoices(state: dict[str, Any]) -> str:
    inv_rows = [
        [
            _e(i["id"]),
            _e(i["customer_id"]),
            f'<span class="status">{_e(i["status"])}</span>',
            _e(_money(i["subtotal_cents"])),
            f"{_e(i['tax_rate_bps'])} bps",
            _e(_money(i["tax_cents"])),
            _e(_money(i["total_cents"])),
            _e(i.get("memo")),
        ]
        for i in state["invoices"]
    ]
    item_rows = [
        [
            _e(it["id"]),
            _e(it["customer_id"]),
            _e(it["description"]),
            _e(_money(it["amount_cents"])),
            _e(it.get("invoice_id") or "pending"),
        ]
        for it in state["pending_invoice_items"]
    ]
    return (
        "<h2>Invoices</h2>"
        + _table(
            ["ID", "Customer", "Status", "Subtotal", "Tax rate", "Tax", "Total", "Memo"],
            inv_rows,
            "No invoices.",
        )
        + "<h2>Invoice items</h2>"
        + _table(["ID", "Customer", "Description", "Amount", "Invoice"], item_rows, "None.")
    )


def _events(state: dict[str, Any]) -> str:
    rows = [
        [_e(ev["at"]), f"<code>{_e(ev['tool'])}</code>", _e(ev["result_summary"])]
        for ev in reversed(state["event_log"])
    ]
    return _table(["At", "Tool", "Result"], rows, "No tool calls yet.")


def render_workspace(state: dict[str, Any], tab: str, sig: str | None) -> str:
    workspace_id = state["workspace_id"]
    tab = tab if tab in dict(TABS) else "tickets"
    sig_q = f"&sig={quote(sig)}" if sig else ""
    nav = "".join(
        f'<a href="?tab={key}{sig_q}"'
        + (' aria-current="page"' if key == tab else "")
        + f">{_e(label)}</a>"
        for key, label in TABS
    )
    if tab == "tickets":
        content = _tickets(state, workspace_id, sig)
    elif tab == "customers":
        content = _customers(state)
    elif tab == "products":
        content = _products(state)
    elif tab == "invoices":
        content = _invoices(state)
    else:
        content = _events(state)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="5">
<title>Sandbox {_e(workspace_id)}</title><style>{_CSS}</style></head>
<body><header><h1>Demo SaaS sandbox</h1>
<small>Workspace {_e(workspace_id)} · dataset {_e(state["dataset"])} · refreshes every 5 s</small>
</header><nav aria-label="Sections">{nav}</nav><main>{content}</main></body></html>"""
