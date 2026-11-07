"""Live Stripe (test mode) back end for configurable installs (05 §6.4).

The buyer's restricted/test key is decrypted per call (`Vault.decrypt_ref`), used for one
`StripeClient` and dropped. Writes pass `Idempotency-Key: <run_id>:<idempotency_key>` so a
retried attempt never repeats an effect. Results are mapped to the catalog's output schemas
(the same shapes the sandbox returns).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import stripe
from am_common.errors import ApiError
from am_contracts.tools import ToolDescriptor

from am_broker.crypto import Vault, VaultError


def _tool_error(code: str, message: str) -> ApiError:
    return ApiError(422, "TOOL_ERROR", message, {"tool_code": code})


def _iso(ts: Any) -> str:
    return datetime.fromtimestamp(int(ts or 0), UTC).isoformat().replace("+00:00", "Z")


def _get(obj: Any, key: str, default: Any = None) -> Any:
    try:
        value = obj[key]
    except (KeyError, TypeError, AttributeError):
        return default
    return default if value is None else value


def _customer(c: Any) -> dict[str, Any]:
    address = _get(c, "address")
    addr = None
    if address and _get(address, "country"):
        addr = {
            "country": _get(address, "country"),
            "state": _get(address, "state"),
            "postal_code": _get(address, "postal_code"),
        }
    return {
        "id": _get(c, "id"),
        "email": _get(c, "email", ""),
        "name": _get(c, "name", ""),
        "address": addr,
        "created_at": _iso(_get(c, "created")),
    }


def _charge(ch: Any) -> dict[str, Any]:
    return {
        "id": _get(ch, "id"),
        "customer_id": _get(ch, "customer", ""),
        "amount_cents": int(_get(ch, "amount", 0)),
        "currency": "usd",
        "description": _get(ch, "description", ""),
        "status": "succeeded",
        "refunded_cents": int(_get(ch, "amount_refunded", 0)),
        "created_at": _iso(_get(ch, "created")),
    }


def _product(p: Any) -> dict[str, Any] | None:
    price = _get(p, "default_price")
    if not price or isinstance(price, str):
        return None  # a product without an expanded default price cannot be offered
    recurring = _get(price, "recurring")
    return {
        "id": _get(p, "id"),
        "name": _get(p, "name", ""),
        "market_key": _get(_get(p, "metadata", {}), "market_key", _get(p, "id")),
        "active": bool(_get(p, "active", False)),
        "default_price": {
            "id": _get(price, "id"),
            "unit_amount_cents": int(_get(price, "unit_amount", 0)),
            "recurring_interval": _get(recurring, "interval") if recurring else None,
        },
    }


def map_stripe_error(exc: stripe.StripeError) -> ApiError:
    message = str(getattr(exc, "user_message", None) or exc)[:500]
    if isinstance(exc, stripe.APIConnectionError):
        return ApiError(502, "UPSTREAM_ERROR", "Could not reach Stripe", {"service": "stripe"})
    status = getattr(exc, "http_status", None)
    code = getattr(exc, "code", None)
    if status == 404 or code == "resource_missing":
        return _tool_error("NOT_FOUND", message)
    if status in (401, 403) or isinstance(exc, stripe.PermissionError | stripe.AuthenticationError):
        return _tool_error("PROVIDER_ERROR", message)
    if code in ("charge_already_refunded", "amount_too_large") or "exceed" in message.lower():
        return _tool_error("CONFLICT", message)
    if isinstance(exc, stripe.InvalidRequestError) or status == 400:
        return _tool_error("INVALID_ARGS", message)
    return ApiError(502, "UPSTREAM_ERROR", "Stripe failed", {"service": "stripe"})


class LiveStripe:
    def __init__(self, vault: Vault, *, api_base: str = "https://api.stripe.com") -> None:
        self.vault = vault
        self.api_base = api_base

    def _client(self, secret: dict[str, Any]) -> stripe.StripeClient:
        try:
            api_key = self.vault.decrypt_ref(secret)["api_key"]
        except (VaultError, KeyError) as exc:
            raise _tool_error("PROVIDER_ERROR", "The stored credential could not be used") from exc
        return stripe.StripeClient(
            api_key,
            http_client=stripe.HTTPXClient(),
            base_addresses={"api": self.api_base},
            max_network_retries=0,
        )

    async def call(
        self,
        tool: ToolDescriptor,
        args: dict[str, Any],
        *,
        idempotency_key: str | None,
        secret: dict[str, Any],
        run_id: str,
    ) -> dict[str, Any]:
        client = self._client(secret)
        v1 = client.v1
        name = tool.name
        try:
            if name == "stripe.find_customer":
                found = await v1.customers.list_async(params={"email": args["email"], "limit": 1})
                data = list(found.data)
                return {"customer": _customer(data[0]) if data else None}
            if name == "stripe.get_customer":
                c = await v1.customers.retrieve_async(args["customer_id"])
                if _get(c, "deleted"):
                    raise _tool_error("NOT_FOUND", f"customer {args['customer_id']} was deleted")
                return {"customer": _customer(c)}
            if name == "stripe.list_charges":
                await v1.customers.retrieve_async(args["customer_id"])  # NOT_FOUND if unknown
                charges = await v1.charges.list_async(
                    params={"customer": args["customer_id"], "limit": int(args.get("limit", 10))}
                )
                return {
                    "charges": [
                        _charge(ch) for ch in charges.data if _get(ch, "status") == "succeeded"
                    ]
                }
            if name == "stripe.create_refund":
                refund = await v1.refunds.create_async(
                    params={
                        "charge": args["charge_id"],
                        "amount": int(args["amount_cents"]),
                        "reason": args["reason"],
                    },
                    options={"idempotency_key": f"{run_id}:{idempotency_key}"},
                )
                status = _get(refund, "status")
                if status in ("failed", "canceled"):
                    raise _tool_error("PROVIDER_ERROR", f"Stripe refund {status}")
                # `pending` refunds were accepted and settle later; the catalog shape has only
                # `succeeded`.
                return {
                    "refund_id": _get(refund, "id"),
                    "status": "succeeded",
                    "amount_cents": int(_get(refund, "amount", 0)),
                }
            if name == "stripe.list_products":
                products = await v1.products.list_async(
                    params={
                        "active": True,
                        "limit": int(args.get("limit", 20)),
                        "expand": ["data.default_price"],
                    }
                )
                mapped = (_product(p) for p in products.data)
                return {"products": [p for p in mapped if p is not None]}
        except stripe.StripeError as exc:
            raise map_stripe_error(exc) from None  # `from None`: keep request details out
        raise _tool_error("PROVIDER_ERROR", f"{name} is not available in live mode yet (P3)")
