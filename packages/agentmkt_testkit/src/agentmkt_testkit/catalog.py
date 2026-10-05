"""Tool descriptors used by the FakeBroker (docs/plan/05 §6).

The authoritative catalog is SP's `contracts/tools/tool-catalog.yaml`. When it (and
`am_contracts.tools.load_tool_catalog`) exist they are used; until then the built-in table
below, transcribed from 05 §6.2, stands in.  # WORKAROUND(pre-P1-SP-00)
"""

import importlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

_REPO_CATALOG = Path(__file__).resolve().parents[4] / "contracts" / "tools" / "tool-catalog.yaml"


@dataclass(frozen=True)
class ToolDescriptor:
    name: str
    title: str
    description: str
    risk: str = "low"
    side_effect: bool = False
    phase: int = 1
    input_schema: dict[str, Any] = field(default_factory=lambda: {"type": "object"})
    output_schema: dict[str, Any] = field(default_factory=lambda: {"type": "object"})
    monetary_fact: str | None = None
    facts: tuple[str, ...] = ()
    always_requires_approval: bool = False
    approval_title: str | None = None
    consequence: str | None = None

    @property
    def connector(self) -> str:
        return self.name.split(".", 1)[0]

    def public(self) -> dict[str, Any]:
        """The descriptor as `GET /sdk/v1/tools` returns it."""
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "risk": self.risk,
            "side_effect": self.side_effect,
            "phase": self.phase,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "monetary_fact": self.monetary_fact,
            "facts": list(self.facts),
            "always_requires_approval": self.always_requires_approval,
            "approval_title": self.approval_title,
            "consequence": self.consequence,
        }


def _obj(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": required,
        "properties": props,
    }


_ID = {"type": "string", "minLength": 1, "maxLength": 128}
_STATUS = {"enum": ["open", "pending", "solved", "escalated", "all"], "default": "open"}

BUILTIN: tuple[ToolDescriptor, ...] = (
    ToolDescriptor(
        "helpdesk.list_tickets",
        "Read your support tickets",
        "List tickets in your helpdesk with their subject, text and status.",
        input_schema=_obj(
            {
                "status": _STATUS,
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
            [],
        ),
    ),
    ToolDescriptor(
        "helpdesk.get_ticket",
        "Read one support ticket",
        "Read a ticket and its comments.",
        input_schema=_obj({"ticket_id": _ID}, ["ticket_id"]),
    ),
    ToolDescriptor(
        "helpdesk.reply_ticket",
        "Reply to support tickets",
        "Post a reply to a ticket and change its status.",
        risk="medium",
        side_effect=True,
        input_schema=_obj(
            {
                "ticket_id": _ID,
                "body": {"type": "string", "minLength": 1, "maxLength": 5000},
                "new_status": {"enum": ["pending", "solved"]},
            },
            ["ticket_id", "body", "new_status"],
        ),
        approval_title="Reply to ticket {args.ticket_id}",
        consequence="The customer will receive this reply by email.",
    ),
    ToolDescriptor(
        "helpdesk.escalate_ticket",
        "Escalate support tickets",
        "Mark a ticket as escalated with a note.",
        side_effect=True,
        input_schema=_obj(
            {"ticket_id": _ID, "note": {"type": "string", "minLength": 1, "maxLength": 2000}},
            ["ticket_id", "note"],
        ),
        approval_title="Escalate ticket {args.ticket_id}",
    ),
    ToolDescriptor(
        "stripe.find_customer",
        "Look up customers",
        "Find a customer by email address.",
        phase=2,
        input_schema=_obj({"email": {"type": "string", "minLength": 3}}, ["email"]),
    ),
    ToolDescriptor(
        "stripe.get_customer",
        "Read customer details",
        "Read one customer.",
        phase=2,
        input_schema=_obj({"customer_id": _ID}, ["customer_id"]),
    ),
    ToolDescriptor(
        "stripe.list_charges",
        "Read payments",
        "List a customer's charges, newest first.",
        phase=2,
        input_schema=_obj(
            {
                "customer_id": _ID,
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 10},
            },
            ["customer_id"],
        ),
    ),
    ToolDescriptor(
        "stripe.create_refund",
        "Refund payments",
        "Refund all or part of a charge.",
        risk="high",
        side_effect=True,
        phase=2,
        input_schema=_obj(
            {
                "charge_id": _ID,
                "amount_cents": {"type": "integer", "minimum": 1},
                "reason": {"enum": ["requested_by_customer", "duplicate", "fraudulent"]},
            },
            ["charge_id", "amount_cents", "reason"],
        ),
        monetary_fact="amount_cents",
        facts=("amount_cents",),
        approval_title="Refund {facts.amount_cents_usd} on charge {args.charge_id}",
        consequence="Money will be returned to the customer's card. This cannot be undone.",
    ),
    ToolDescriptor(
        "stripe.list_products",
        "Read products and prices",
        "List active products with their default price.",
        phase=2,
        input_schema=_obj(
            {"limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20}}, []
        ),
    ),
    ToolDescriptor("stripe.sales_summary", "Read sales", "Sales of one product.", phase=3),
    ToolDescriptor(
        "stripe.update_product_price",
        "Change prices",
        "Set a new default price for a product.",
        risk="high",
        side_effect=True,
        phase=3,
        facts=("old_unit_amount_cents", "new_unit_amount_cents", "change_pct", "abs_change_pct"),
        approval_title=(
            "Change price of {args.product_id} to {facts.new_unit_amount_cents_usd} "
            "({facts.change_pct}%)"
        ),
        consequence="New customers will be charged the new price.",
    ),
    ToolDescriptor(
        "stripe.list_pending_invoice_items", "Read invoice items", "Pending items.", phase=3
    ),
    ToolDescriptor(
        "stripe.create_draft_invoice",
        "Create draft invoices",
        "Create a draft invoice from a customer's pending items.",
        risk="medium",
        side_effect=True,
        phase=3,
        facts=("total_cents",),
        approval_title="Create draft invoice for {args.customer_id}",
    ),
    ToolDescriptor(
        "stripe.finalize_invoice",
        "Send invoices",
        "Finalize a draft invoice and send it.",
        risk="high",
        side_effect=True,
        phase=3,
        facts=("total_cents",),
        always_requires_approval=True,
        approval_title="Finalize and send invoice {args.invoice_id} ({facts.total_cents_usd})",
        consequence="The invoice will be sent to the customer and become payable.",
    ),
    ToolDescriptor("market.competitor_prices", "Read competitor prices", "Prices.", phase=3),
    ToolDescriptor("market.review_sentiment", "Read review sentiment", "Sentiment.", phase=3),
    ToolDescriptor("tax.lookup_rate", "Look up sales tax rates", "Tax rate.", phase=3),
    ToolDescriptor("tax.filing_calendar", "Read tax filing deadlines", "Deadlines.", phase=3),
)


def _from_raw(raw: Any) -> list[ToolDescriptor]:
    def get(obj: Any, key: str, default: Any = None) -> Any:
        return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)

    tools = get(raw, "tools", []) or []
    out = []
    for t in tools:
        out.append(
            ToolDescriptor(
                name=str(get(t, "name")),
                title=str(get(t, "title", get(t, "name"))),
                description=str(get(t, "description", "")),
                risk=str(get(t, "risk", "low")),
                side_effect=bool(get(t, "side_effect", False)),
                phase=int(get(t, "phase", 1) or 1),
                input_schema=dict(get(t, "input_schema", None) or {"type": "object"}),
                output_schema=dict(get(t, "output_schema", None) or {"type": "object"}),
                monetary_fact=get(t, "monetary_fact"),
                facts=tuple(get(t, "facts", None) or ()),
                always_requires_approval=bool(get(t, "always_requires_approval", False)),
                approval_title=get(t, "approval_title"),
                consequence=get(t, "consequence"),
            )
        )
    return out


def load_catalog(path: str | Path | None = None) -> dict[str, ToolDescriptor]:
    """Tool descriptors by name: the real catalog when available, else the built-in table."""
    candidate = Path(path or os.environ.get("AM_TOOL_CATALOG_PATH", "") or _REPO_CATALOG)
    if candidate.is_file():
        try:
            loader = importlib.import_module("am_contracts.tools").load_tool_catalog
            raw: Any = loader(candidate)
        except (ImportError, AttributeError):
            raw = yaml.safe_load(candidate.read_text())
        tools = _from_raw(raw)
        if tools:
            return {t.name: t for t in tools}
    return {t.name: t for t in BUILTIN}


def catalog_for_manifest() -> dict[str, Any]:
    """The catalog in the shape `am_manifest.validate_manifest` accepts."""
    return {"tools": [{"name": t.name, "phase": t.phase} for t in load_catalog().values()]}
