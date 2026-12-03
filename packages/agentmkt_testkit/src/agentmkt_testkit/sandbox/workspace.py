"""In-memory sandbox workspace (stand-in for `demo_saas_core.Workspace`, docs/plan/06 §3.3, §3.6).

Pure Python: no I/O, no network. The clock is injectable (`Workspace(state, clock=...)`).
"""

import copy
import hashlib
import json
import os
import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any, Literal

from jsonschema import Draft202012Validator

from agentmkt_testkit.sandbox import datasets

ToolCode = Literal["NOT_FOUND", "INVALID_ARGS", "CONFLICT"]

LIST_FIELDS = (
    "tickets",
    "ticket_comments",
    "customers",
    "charges",
    "refunds",
    "products",
    "prices",
    "daily_sales",
    "competitor_prices",
    "reviews",
    "pending_invoice_items",
    "invoices",
    "faq_documents",
    "event_log",
)
MUTATING_TOOLS = frozenset(
    {"helpdesk.reply_ticket", "helpdesk.escalate_ticket", "stripe.create_refund"}
)


class ToolError(Exception):
    def __init__(self, code: ToolCode, message: str):
        super().__init__(f"{code}: {message}")
        self.code: ToolCode = code
        self.message = message


def _obj(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": required,
        "properties": props,
    }


_ID = {"type": "string", "minLength": 1}
#: Built-in input schemas from the args column of docs/plan/05 §6.2 (used until the catalog exists).
BUILTIN_SCHEMAS: dict[str, dict[str, Any]] = {
    "helpdesk.list_tickets": _obj(
        {
            "status": {
                "enum": ["open", "pending", "solved", "escalated", "all"],
                "default": "open",
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
        },
        [],
    ),
    "helpdesk.get_ticket": _obj({"ticket_id": _ID}, ["ticket_id"]),
    "helpdesk.reply_ticket": _obj(
        {
            "ticket_id": _ID,
            "body": {"type": "string", "minLength": 1, "maxLength": 5000},
            "new_status": {"enum": ["pending", "solved"]},
        },
        ["ticket_id", "body", "new_status"],
    ),
    "helpdesk.escalate_ticket": _obj(
        {"ticket_id": _ID, "note": {"type": "string", "minLength": 1, "maxLength": 2000}},
        ["ticket_id", "note"],
    ),
    "stripe.find_customer": _obj({"email": {"type": "string", "minLength": 1}}, ["email"]),
    "stripe.get_customer": _obj({"customer_id": _ID}, ["customer_id"]),
    "stripe.list_charges": _obj(
        {
            "customer_id": _ID,
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
        },
        ["customer_id"],
    ),
    "stripe.create_refund": _obj(
        {
            "charge_id": _ID,
            "amount_cents": {"type": "integer", "minimum": 1},
            "reason": {"enum": ["requested_by_customer", "duplicate", "fraudulent"]},
        },
        ["charge_id", "amount_cents", "reason"],
    ),
    "stripe.list_products": _obj(
        {"limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20}}, []
    ),
}


def _find_catalog_path() -> Path | None:
    env = os.environ.get("AM_TOOL_CATALOG_PATH")
    if env and Path(env).is_file():
        return Path(env)
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "contracts" / "tools" / "tool-catalog.yaml"
        if candidate.is_file():
            return candidate
    return None


@cache
def _catalog_schemas() -> dict[str, dict[str, Any]]:
    """Input schemas from SP's tool catalog when it exists, else {}."""
    path = _find_catalog_path()
    if path is None:
        return {}
    try:
        from am_contracts.tools import (  # type: ignore[import-not-found, unused-ignore]
            load_tool_catalog,
        )
    except ImportError:
        return {}
    catalog = load_tool_catalog(path)
    tools = getattr(catalog, "tools", [])
    items = tools.values() if isinstance(tools, dict) else tools
    out: dict[str, dict[str, Any]] = {}
    for t in items:
        schema = getattr(t, "input_schema", None)
        if isinstance(schema, dict):
            out[str(t.name)] = schema
    return out


def input_schema(tool: str) -> dict[str, Any] | None:
    return _catalog_schemas().get(tool) or BUILTIN_SCHEMAS.get(tool)


def _with_defaults(schema: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    out = dict(args)
    for name, prop in (schema.get("properties") or {}).items():
        if name not in out and isinstance(prop, dict) and "default" in prop:
            out[name] = copy.deepcopy(prop["default"])
    return out


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class Workspace:
    """One isolated sandbox state."""

    def __init__(self, state: dict[str, Any], *, clock: Callable[[], datetime] | None = None):
        self._clock = clock or (lambda: datetime.now(UTC))
        self._s: dict[str, Any] = copy.deepcopy(state)
        for name in LIST_FIELDS:
            self._s.setdefault(name, [])
        self._s.setdefault("idempotency", {})
        self._s.setdefault("webhook", None)

    # --- construction -----------------------------------------------------------

    @classmethod
    def from_dataset(
        cls,
        name: str = "default",
        *,
        seed: int = 42,
        workspace_id: str | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> "Workspace":
        now = (clock or (lambda: datetime.now(UTC)))()
        state: dict[str, Any] = {
            "workspace_id": workspace_id or "ws_" + secrets.token_hex(8),
            "dataset": name,
            "created_at": _iso(now),
            **datasets.generate(name, seed, now=now),
            "idempotency": {},
            "webhook": None,
            "event_log": [],
        }
        return cls(state, clock=clock)

    @classmethod
    def from_state(
        cls, state: dict[str, Any], *, clock: Callable[[], datetime] | None = None
    ) -> "Workspace":
        return cls(state, clock=clock)

    # --- state ----------------------------------------------------------------------

    @property
    def workspace_id(self) -> str:
        return str(self._s.get("workspace_id", ""))

    def state(self) -> dict[str, Any]:
        """A JSON-serialisable deep copy of the WorkspaceState."""
        data: dict[str, Any] = json.loads(json.dumps(self._s))
        return data

    def documents(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self._s["faq_documents"])

    def set_webhook(self, url: str, secret: str) -> None:
        self._s["webhook"] = {"url": url, "secret": secret}

    def apply_patch(self, patch: dict[str, Any]) -> None:
        """`{"<entity list>": [objects]}`: replace the entity with the same `id`, else append."""
        for name, items in patch.items():
            if name not in LIST_FIELDS or name == "event_log":
                raise ValueError(f"cannot patch '{name}'")
            if not isinstance(items, list):
                raise ValueError(f"patch '{name}' must be a list")
            target: list[dict[str, Any]] = self._s[name]
            for item in items:
                if not isinstance(item, dict):
                    raise ValueError(f"patch '{name}' items must be objects")
                key = "id" if name != "faq_documents" else "filename"
                for i, existing in enumerate(target):
                    if key in item and existing.get(key) == item[key]:
                        target[i] = copy.deepcopy(item)
                        break
                else:
                    target.append(copy.deepcopy(item))

    # --- tools ------------------------------------------------------------------------

    def call_tool(
        self, tool: str, args: dict[str, Any], idempotency_key: str | None = None
    ) -> dict[str, Any]:
        schema = input_schema(tool)
        handler = getattr(self, "_t_" + tool.replace(".", "_"), None)
        if schema is None or handler is None:
            raise ToolError("INVALID_ARGS", f"tool '{tool}' is not available in the sandbox")
        if not isinstance(args, dict):
            raise ToolError("INVALID_ARGS", "args must be an object")
        errors = sorted(Draft202012Validator(schema).iter_errors(args), key=lambda e: e.path)
        if errors:
            raise ToolError("INVALID_ARGS", errors[0].message)
        full = _with_defaults(schema, args)
        mutating = tool in MUTATING_TOOLS
        store_key = f"{tool}:{idempotency_key}" if idempotency_key is not None else None
        if mutating and store_key is not None and store_key in self._s["idempotency"]:
            stored: dict[str, Any] = copy.deepcopy(self._s["idempotency"][store_key])
            return stored
        result: dict[str, Any] = handler(full)
        if mutating:
            if store_key is not None:
                self._s["idempotency"][store_key] = copy.deepcopy(result)
            self._s["event_log"].append(
                {
                    "at": self._now(),
                    "tool": tool,
                    "args": copy.deepcopy(full),
                    "result_summary": json.dumps(result, sort_keys=True)[:500],
                }
            )
        return copy.deepcopy(result)

    def _now(self) -> str:
        return _iso(self._clock())

    def _find(self, name: str, id_: str, what: str) -> dict[str, Any]:
        for item in self._s[name]:
            if item.get("id") == id_:
                found: dict[str, Any] = item
                return found
        raise ToolError("NOT_FOUND", f"{what} '{id_}' not found")

    def _new_id(self, prefix: str, n: int, *parts: Any) -> str:
        seed = json.dumps([self.workspace_id, len(self._s["event_log"]), *parts], default=str)
        return prefix + hashlib.sha256(seed.encode()).hexdigest()[:n]

    # helpdesk

    def _t_helpdesk_list_tickets(self, a: dict[str, Any]) -> dict[str, Any]:
        tickets = [
            t for t in self._s["tickets"] if a["status"] == "all" or t["status"] == a["status"]
        ]
        tickets.sort(key=lambda t: (t["created_at"], t["id"]))
        return {"tickets": tickets[: a["limit"]]}

    def _comments(self, ticket_id: str) -> list[dict[str, Any]]:
        return [
            {k: c[k] for k in ("id", "author", "body", "created_at")}
            for c in self._s["ticket_comments"]
            if c["ticket_id"] == ticket_id
        ]

    def _t_helpdesk_get_ticket(self, a: dict[str, Any]) -> dict[str, Any]:
        ticket = self._find("tickets", a["ticket_id"], "ticket")
        return {"ticket": ticket, "comments": self._comments(ticket["id"])}

    def _add_comment(self, ticket: dict[str, Any], body: str) -> str:
        cid = f"c-{len(self._s['ticket_comments']) + 1:05d}"
        now = self._now()
        self._s["ticket_comments"].append(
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

    def _t_helpdesk_reply_ticket(self, a: dict[str, Any]) -> dict[str, Any]:
        ticket = self._find("tickets", a["ticket_id"], "ticket")
        if ticket["status"] == "escalated":
            raise ToolError("CONFLICT", f"ticket '{ticket['id']}' is escalated")
        cid = self._add_comment(ticket, a["body"])
        ticket["status"] = a["new_status"]
        return {"comment_id": cid, "status": ticket["status"]}

    def _t_helpdesk_escalate_ticket(self, a: dict[str, Any]) -> dict[str, Any]:
        ticket = self._find("tickets", a["ticket_id"], "ticket")
        self._add_comment(ticket, f"[escalated] {a['note']}")
        ticket["status"] = "escalated"
        return {"status": "escalated"}

    # stripe

    def _t_stripe_find_customer(self, a: dict[str, Any]) -> dict[str, Any]:
        email = a["email"].lower()
        for c in self._s["customers"]:
            if str(c.get("email", "")).lower() == email:
                return {"customer": c}
        return {"customer": None}

    def _t_stripe_get_customer(self, a: dict[str, Any]) -> dict[str, Any]:
        return {"customer": self._find("customers", a["customer_id"], "customer")}

    def _t_stripe_list_charges(self, a: dict[str, Any]) -> dict[str, Any]:
        self._find("customers", a["customer_id"], "customer")
        charges = [c for c in self._s["charges"] if c["customer_id"] == a["customer_id"]]
        charges.sort(key=lambda c: (c["created_at"], c["id"]), reverse=True)
        return {"charges": charges[: a["limit"]]}

    def _t_stripe_create_refund(self, a: dict[str, Any]) -> dict[str, Any]:
        charge = self._find("charges", a["charge_id"], "charge")
        remaining = int(charge["amount_cents"]) - int(charge.get("refunded_cents", 0))
        if a["amount_cents"] > remaining:
            raise ToolError(
                "CONFLICT", f"amount exceeds the refundable {remaining} cents on '{charge['id']}'"
            )
        rid = self._new_id("re_", 24, charge["id"], a["amount_cents"])
        self._s["refunds"].append(
            {
                "id": rid,
                "charge_id": charge["id"],
                "amount_cents": a["amount_cents"],
                "reason": a["reason"],
                "status": "succeeded",
                "created_at": self._now(),
            }
        )
        charge["refunded_cents"] = int(charge.get("refunded_cents", 0)) + a["amount_cents"]
        return {"refund_id": rid, "status": "succeeded", "amount_cents": a["amount_cents"]}

    def _t_stripe_list_products(self, a: dict[str, Any]) -> dict[str, Any]:
        prices = {p["id"]: p for p in self._s["prices"]}
        out = []
        for p in self._s["products"]:
            price = prices.get(p.get("default_price_id", ""))
            if not p.get("active") or price is None:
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
        return {"products": out[: a["limit"]]}


__all__ = ["BUILTIN_SCHEMAS", "MUTATING_TOOLS", "ToolError", "Workspace", "input_schema"]
