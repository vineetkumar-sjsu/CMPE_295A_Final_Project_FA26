"""`Workspace`: one isolated sandbox state and its tool semantics (docs/plan/06 §3.3, §3.5, §3.6).

Pure Python: no I/O, no network, and no clock except `datetime.now(UTC)`, which is injectable.
"""

from __future__ import annotations

import copy
import secrets
import string
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from am_contracts.demo_saas import WorkspaceState
from jsonschema.validators import Draft202012Validator

from . import datasets
from ._catalog import get_catalog

ToolErrorCode = Literal["NOT_FOUND", "INVALID_ARGS", "CONFLICT"]
Clock = Callable[[], datetime]

# Tools served by a workspace (the `tax.*` tools are local, see `demo_saas_core.tax`).
SANDBOX_CONNECTORS = ("helpdesk", "stripe", "market")

# Entity lists that a patch may touch; those without an `id` are append-only.
_ID_LISTS = (
    "tickets",
    "ticket_comments",
    "customers",
    "charges",
    "refunds",
    "products",
    "prices",
    "reviews",
    "pending_invoice_items",
    "invoices",
)
_APPEND_LISTS = ("daily_sales", "competitor_prices")
_KEYED_LISTS = {"faq_documents": "filename"}

# Internal tools: not in the catalog (the broker uses them for facts only, 05 §6.3).
INTERNAL_TOOLS: dict[str, dict[str, Any]] = {
    "stripe._get_invoice": {
        "type": "object",
        "additionalProperties": False,
        "required": ["invoice_id"],
        "properties": {"invoice_id": {"type": "string"}},
    },
}


class ToolError(Exception):
    """A tool failed in a way the agent should see (maps to HTTP 404/422 `TOOL_ERROR`)."""

    def __init__(self, code: ToolErrorCode, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code: ToolErrorCode = code
        self.message = message


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _rand_id(prefix: str, n: int) -> str:
    alphabet = string.ascii_letters + string.digits
    return prefix + "".join(secrets.choice(alphabet) for _ in range(n))


def new_workspace_id() -> str:
    return "ws_" + secrets.token_hex(8)


class Workspace:
    def __init__(self, state: dict[str, Any], *, clock: Clock | None = None) -> None:
        # Validate the shape once, then keep a plain JSON dict as the working copy.
        self._state: dict[str, Any] = WorkspaceState.model_validate(state).model_dump(mode="json")
        self._clock: Clock = clock or _now

    # --- construction ---------------------------------------------------------------------

    @classmethod
    def from_dataset(
        cls,
        name: str = "default",
        *,
        seed: int = 42,
        workspace_id: str | None = None,
        clock: Clock | None = None,
    ) -> Workspace:
        if name not in datasets.DATASETS:
            raise ToolError("INVALID_ARGS", f"unknown dataset {name!r}")
        created = (clock or _now)()
        state = datasets.build(
            name, seed=seed, workspace_id=workspace_id or new_workspace_id(), created_at=created
        )
        return cls(state, clock=clock)

    @classmethod
    def from_state(cls, state: dict[str, Any], *, clock: Clock | None = None) -> Workspace:
        return cls(copy.deepcopy(state), clock=clock)

    # --- accessors ------------------------------------------------------------------------

    @property
    def workspace_id(self) -> str:
        return str(self._state["workspace_id"])

    def state(self) -> dict[str, Any]:
        return copy.deepcopy(self._state)

    def documents(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self._state["faq_documents"])

    def set_webhook(self, url: str, secret: str) -> None:
        self._state["webhook"] = {"url": url, "secret": secret}

    # --- patches (06 §3.5) ----------------------------------------------------------------

    def apply_patch(self, patch: dict[str, Any]) -> None:
        """Objects replace existing entities with the same id, otherwise they are appended."""
        new = copy.deepcopy(self._state)
        for key, items in patch.items():
            if not isinstance(items, list):
                raise ToolError("INVALID_ARGS", f"patch[{key!r}] must be a list")
            if key in _ID_LISTS or key in _KEYED_LISTS:
                id_field = _KEYED_LISTS.get(key, "id")
                current: list[dict[str, Any]] = new[key]
                index = {e[id_field]: i for i, e in enumerate(current)}
                for obj in items:
                    if not isinstance(obj, dict) or id_field not in obj:
                        raise ToolError("INVALID_ARGS", f"patch[{key!r}] items need {id_field!r}")
                    if obj[id_field] in index:
                        current[index[obj[id_field]]] = obj
                    else:
                        index[obj[id_field]] = len(current)
                        current.append(obj)
            elif key in _APPEND_LISTS:
                new[key].extend(items)
            else:
                raise ToolError("INVALID_ARGS", f"patch key {key!r} is not an entity list")
        try:
            self._state = WorkspaceState.model_validate(new).model_dump(mode="json")
        except ValueError as exc:
            raise ToolError("INVALID_ARGS", f"patch produces an invalid state: {exc}") from exc

    # --- tools (06 §3.3) ------------------------------------------------------------------

    def call_tool(
        self, tool: str, args: dict[str, Any], idempotency_key: str | None = None
    ) -> dict[str, Any]:
        handler = _HANDLERS.get(tool)
        descriptor = get_catalog().get(tool)
        if handler is not None and tool in INTERNAL_TOOLS:
            input_schema, side_effect = INTERNAL_TOOLS[tool], False
        elif (
            handler is None or descriptor is None or descriptor.connector not in SANDBOX_CONNECTORS
        ):
            raise ToolError("INVALID_ARGS", f"tool {tool!r} is not available in the sandbox")
        else:
            input_schema, side_effect = descriptor.input_schema, descriptor.side_effect
        args = _with_defaults(input_schema, args)
        errors = sorted(Draft202012Validator(input_schema).iter_errors(args), key=lambda e: e.path)
        if errors:
            first = errors[0]
            where = ".".join(str(p) for p in first.path) or "args"
            raise ToolError("INVALID_ARGS", f"{where}: {first.message}")

        idem_slot = f"{tool}:{idempotency_key}" if idempotency_key else None
        if side_effect and idem_slot and idem_slot in self._state["idempotency"]:
            return copy.deepcopy(self._state["idempotency"][idem_slot])

        result = handler(self, args)

        if side_effect:
            if idem_slot:
                self._state["idempotency"][idem_slot] = copy.deepcopy(result)
            self._state["event_log"].append(
                {
                    "at": _iso(self._clock()),
                    "tool": tool,
                    "args": copy.deepcopy(args),
                    "result_summary": _summary(result),
                }
            )
        return result

    # --- helpers --------------------------------------------------------------------------

    def _find(self, kind: str, entity_id: str, label: str) -> dict[str, Any]:
        for e in self._state[kind]:
            if e["id"] == entity_id:
                return e  # type: ignore[no-any-return]
        raise ToolError("NOT_FOUND", f"{label} {entity_id} not found")

    def _ts(self) -> str:
        return _iso(self._clock())

    # helpdesk

    def _list_tickets(self, args: dict[str, Any]) -> dict[str, Any]:
        status = args["status"]
        tickets = [t for t in self._state["tickets"] if status == "all" or t["status"] == status]
        tickets.sort(key=lambda t: t["created_at"])
        return {"tickets": copy.deepcopy(tickets[: args["limit"]])}

    def _get_ticket(self, args: dict[str, Any]) -> dict[str, Any]:
        ticket = self._find("tickets", args["ticket_id"], "ticket")
        comments = [
            {k: c[k] for k in ("id", "author", "body", "created_at")}
            for c in self._state["ticket_comments"]
            if c["ticket_id"] == ticket["id"]
        ]
        comments.sort(key=lambda c: c["created_at"])
        return {"ticket": copy.deepcopy(ticket), "comments": comments}

    def _add_comment(self, ticket: dict[str, Any], body: str) -> str:
        n = sum(1 for c in self._state["ticket_comments"] if c["ticket_id"] == ticket["id"]) + 1
        cid = f"c-{ticket['id'].removeprefix('t-')}-{n}"
        now = self._ts()
        self._state["ticket_comments"].append(
            {
                "id": cid,
                "ticket_id": ticket["id"],
                "author": "agent",
                "body": body,
                "created_at": now,
            }
        )
        ticket["updated_at"] = now
        return cid

    def _reply_ticket(self, args: dict[str, Any]) -> dict[str, Any]:
        ticket = self._find("tickets", args["ticket_id"], "ticket")
        if ticket["status"] == "escalated":
            raise ToolError("CONFLICT", f"ticket {ticket['id']} is escalated to a human")
        cid = self._add_comment(ticket, args["body"])
        ticket["status"] = args["new_status"]
        return {"comment_id": cid, "status": args["new_status"]}

    def _escalate_ticket(self, args: dict[str, Any]) -> dict[str, Any]:
        ticket = self._find("tickets", args["ticket_id"], "ticket")
        self._add_comment(ticket, f"[escalated] {args['note']}")
        ticket["status"] = "escalated"
        return {"status": "escalated"}

    # stripe

    def _find_customer(self, args: dict[str, Any]) -> dict[str, Any]:
        email = args["email"].strip().lower()
        match = next((c for c in self._state["customers"] if c["email"].lower() == email), None)
        return {"customer": copy.deepcopy(match)}

    def _get_customer(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"customer": copy.deepcopy(self._find("customers", args["customer_id"], "customer"))}

    def _list_charges(self, args: dict[str, Any]) -> dict[str, Any]:
        cid = args["customer_id"]
        self._find("customers", cid, "customer")
        charges = [c for c in self._state["charges"] if c["customer_id"] == cid]
        charges.sort(key=lambda c: c["created_at"], reverse=True)
        return {"charges": copy.deepcopy(charges[: args["limit"]])}

    def _create_refund(self, args: dict[str, Any]) -> dict[str, Any]:
        charge = self._find("charges", args["charge_id"], "charge")
        remaining = charge["amount_cents"] - charge["refunded_cents"]
        if args["amount_cents"] > remaining:
            raise ToolError(
                "CONFLICT",
                f"refund of {args['amount_cents']} cents exceeds the {remaining} cents left on "
                f"charge {charge['id']}",
            )
        refund = {
            "id": _rand_id("re_", 24),
            "charge_id": charge["id"],
            "amount_cents": args["amount_cents"],
            "reason": args["reason"],
            "status": "succeeded",
            "created_at": self._ts(),
        }
        self._state["refunds"].append(refund)
        charge["refunded_cents"] += args["amount_cents"]
        return {
            "refund_id": refund["id"],
            "status": "succeeded",
            "amount_cents": args["amount_cents"],
        }

    def _list_products(self, args: dict[str, Any]) -> dict[str, Any]:
        prices = {p["id"]: p for p in self._state["prices"]}
        out = []
        for p in self._state["products"]:
            if not p["active"]:
                continue
            price = prices.get(p["default_price_id"])
            if price is None:
                continue
            out.append(
                {
                    "id": p["id"],
                    "name": p["name"],
                    "market_key": p["market_key"],
                    "active": True,
                    "default_price": {
                        "id": price["id"],
                        "unit_amount_cents": price["unit_amount_cents"],
                        "recurring_interval": price["recurring_interval"],
                    },
                }
            )
        return {"products": out[: args["limit"]]}

    def _product(self, product_id: str) -> dict[str, Any]:
        return self._find("products", product_id, "product")

    def _sales_summary(self, args: dict[str, Any]) -> dict[str, Any]:
        product = self._product(args["product_id"])
        rows = sorted(
            (d for d in self._state.get("daily_sales", []) if d["product_id"] == product["id"]),
            key=lambda d: d["date"],
        )[-args["days"] :]
        daily = [
            {"date": d["date"], "units": d["units"], "revenue_cents": d["revenue_cents"]}
            for d in rows
        ]
        return {
            "product_id": product["id"],
            "days": args["days"],
            "units_sold": sum(d["units"] for d in daily),
            "revenue_cents": sum(d["revenue_cents"] for d in daily),
            "daily": daily,
        }

    def _update_product_price(self, args: dict[str, Any]) -> dict[str, Any]:
        product = self._product(args["product_id"])
        old = self._find("prices", product["default_price_id"], "price")
        new = {
            "id": _rand_id("price_", 24),
            "product_id": product["id"],
            "unit_amount_cents": args["new_unit_amount_cents"],
            "recurring_interval": old["recurring_interval"],
            "active": True,
            "created_at": self._ts(),
        }
        self._state["prices"].append(new)
        old["active"] = False
        product["default_price_id"] = new["id"]
        return {
            "product_id": product["id"],
            "old_price_id": old["id"],
            "new_price_id": new["id"],
            "old_unit_amount_cents": old["unit_amount_cents"],
            "new_unit_amount_cents": new["unit_amount_cents"],
        }

    def _pending_items(self, customer_id: str | None) -> list[dict[str, Any]]:
        items = [
            i
            for i in self._state.get("pending_invoice_items", [])
            if i.get("invoice_id") is None and customer_id in (None, i["customer_id"])
        ]
        return sorted(items, key=lambda i: i["created_at"])

    def _list_pending_invoice_items(self, args: dict[str, Any]) -> dict[str, Any]:
        keys = ("id", "customer_id", "description", "amount_cents", "created_at")
        items = self._pending_items(args.get("customer_id"))[: args["limit"]]
        return {"items": [{k: i[k] for k in keys} for i in items]}

    def _create_draft_invoice(self, args: dict[str, Any]) -> dict[str, Any]:
        customer = self._find("customers", args["customer_id"], "customer")
        items = self._pending_items(customer["id"])
        if not items:
            raise ToolError("CONFLICT", f"customer {customer['id']} has no pending invoice items")
        subtotal = sum(i["amount_cents"] for i in items)
        bps = args["tax_rate_bps"]
        tax = (subtotal * bps + 5000) // 10000  # round half up (amounts are non-negative)
        invoice = {
            "id": _rand_id("in_", 24),
            "customer_id": customer["id"],
            "status": "draft",
            "tax_rate_bps": bps,
            "subtotal_cents": subtotal,
            "tax_cents": tax,
            "total_cents": subtotal + tax,
            "memo": args.get("memo"),
            "item_ids": [i["id"] for i in items],
            "created_at": self._ts(),
            "finalized_at": None,
        }
        for i in items:
            i["invoice_id"] = invoice["id"]
        self._state.setdefault("invoices", []).append(invoice)
        return {
            "invoice_id": invoice["id"],
            "status": "draft",
            "subtotal_cents": subtotal,
            "tax_cents": tax,
            "total_cents": subtotal + tax,
            "item_ids": list(invoice["item_ids"]),
        }

    def _finalize_invoice(self, args: dict[str, Any]) -> dict[str, Any]:
        invoice = self._find("invoices", args["invoice_id"], "invoice")
        if invoice["status"] != "draft":
            raise ToolError(
                "CONFLICT", f"invoice {invoice['id']} is {invoice['status']}, not draft"
            )
        invoice["status"] = "open"
        invoice["finalized_at"] = self._ts()
        return {
            "invoice_id": invoice["id"],
            "status": "open",
            "total_cents": invoice["total_cents"],
            "hosted_invoice_url": None,
        }

    def _get_invoice(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"invoice": copy.deepcopy(self._find("invoices", args["invoice_id"], "invoice"))}

    # market

    def _market_key(self, key: str) -> str:
        if not any(p["market_key"] == key for p in self._state.get("products", [])):
            raise ToolError("NOT_FOUND", f"market_key {key} not found")
        return key

    def _competitor_prices(self, args: dict[str, Any]) -> dict[str, Any]:
        key = self._market_key(args["market_key"])
        obs = sorted(
            (o for o in self._state.get("competitor_prices", []) if o["market_key"] == key),
            key=lambda o: (o["observed_at"], o["competitor"]),
        )
        return {
            "market_key": key,
            "observations": [
                {
                    "competitor": o["competitor"],
                    "unit_amount_cents": o["unit_amount_cents"],
                    "observed_at": o["observed_at"],
                }
                for o in obs
            ],
        }

    def _review_sentiment(self, args: dict[str, Any]) -> dict[str, Any]:
        key = self._market_key(args["market_key"])
        since = self._clock() - timedelta(days=args["days"])
        window = [
            r
            for r in self._state.get("reviews", [])
            if r["market_key"] == key and datetime.fromisoformat(r["created_at"]) >= since
        ]
        score = sum((r["rating"] - 3) / 2 for r in window) / len(window) if window else 0.0
        highlights = sorted({r["text"] for r in window}, key=lambda t: (len(t), t))[:5]
        return {
            "market_key": key,
            "score": round(score, 4),
            "sample_size": len(window),
            "highlights": highlights,
        }


def _with_defaults(schema: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(args, dict):
        raise ToolError("INVALID_ARGS", "args must be an object")
    out = dict(args)
    for name, prop in schema.get("properties", {}).items():
        if name not in out and isinstance(prop, dict) and "default" in prop:
            out[name] = copy.deepcopy(prop["default"])
    return out


def _summary(result: dict[str, Any]) -> str:
    return ", ".join(f"{k}={v}" for k, v in result.items() if not isinstance(v, (dict, list)))


_HANDLERS: dict[str, Callable[[Workspace, dict[str, Any]], dict[str, Any]]] = {
    "helpdesk.list_tickets": Workspace._list_tickets,
    "helpdesk.get_ticket": Workspace._get_ticket,
    "helpdesk.reply_ticket": Workspace._reply_ticket,
    "helpdesk.escalate_ticket": Workspace._escalate_ticket,
    "stripe.find_customer": Workspace._find_customer,
    "stripe.get_customer": Workspace._get_customer,
    "stripe.list_charges": Workspace._list_charges,
    "stripe.create_refund": Workspace._create_refund,
    "stripe.list_products": Workspace._list_products,
    "stripe.sales_summary": Workspace._sales_summary,
    "stripe.update_product_price": Workspace._update_product_price,
    "stripe.list_pending_invoice_items": Workspace._list_pending_invoice_items,
    "stripe.create_draft_invoice": Workspace._create_draft_invoice,
    "stripe.finalize_invoice": Workspace._finalize_invoice,
    "stripe._get_invoice": Workspace._get_invoice,
    "market.competitor_prices": Workspace._competitor_prices,
    "market.review_sentiment": Workspace._review_sentiment,
}
