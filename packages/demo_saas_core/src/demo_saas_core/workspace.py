"""`Workspace`: one isolated sandbox state and its tool semantics (docs/plan/06 §3.3, §3.5, §3.6).

Pure Python: no I/O, no network, and no clock except `datetime.now(UTC)`, which is injectable.
"""

from __future__ import annotations

import copy
import secrets
import string
from collections.abc import Callable
from datetime import UTC, datetime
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
        if handler is None or descriptor is None or descriptor.connector not in SANDBOX_CONNECTORS:
            raise ToolError("INVALID_ARGS", f"tool {tool!r} is not available in the sandbox")
        args = _with_defaults(descriptor.input_schema, args)
        errors = sorted(
            Draft202012Validator(descriptor.input_schema).iter_errors(args), key=lambda e: e.path
        )
        if errors:
            first = errors[0]
            where = ".".join(str(p) for p in first.path) or "args"
            raise ToolError("INVALID_ARGS", f"{where}: {first.message}")

        idem_slot = f"{tool}:{idempotency_key}" if idempotency_key else None
        if descriptor.side_effect and idem_slot and idem_slot in self._state["idempotency"]:
            return copy.deepcopy(self._state["idempotency"][idem_slot])

        result = handler(self, args)

        if descriptor.side_effect:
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
    # P3 tools (sales_summary, update_product_price, invoices, market.*) land with P3-SP tasks.
}
