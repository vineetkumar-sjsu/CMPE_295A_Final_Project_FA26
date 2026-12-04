"""Tool execution: the exact algorithm of 05 §3.3 plus the approval protocol of §4.

Shared by `/sdk/v1/tools/*` (and, in P3, the MCP facade), so every front end gets identical
capability checks, validation, policy, approvals, back-end routing, idempotency and reporting.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Protocol

import structlog
from am_common.errors import ApiError
from am_contracts.tools import ToolCatalog, ToolDescriptor
from demo_saas_core import tax as tax_tables
from jsonschema.validators import Draft202012Validator

from am_broker.auth import Principal
from am_broker.control import ControlClient
from am_broker.upstream import Upstream, UpstreamError, envelope

log = structlog.get_logger()

EXEC_TIMEOUT_S = 30.0
DEFAULT_INPUT_WAIT_S = 86400
_SECRET_ARG = re.compile(r"(?i)(token|secret|password|api_?key|card|email)")
_EMAIL = re.compile(r"^([^@]?)[^@]*@(.+)$")
_PLACEHOLDER = re.compile(r"\{(args|facts)\.([A-Za-z0-9_]+)\}")

CHOICES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "x-ui": "choices",
    "required": ["choice"],
    "additionalProperties": False,
    "properties": {
        "choice": {"type": "string", "enum": ["approve", "reject"]},
        "comment": {"type": "string", "maxLength": 1000},
    },
}


# --- pure helpers -----------------------------------------------------------------------


def canonical_json(value: Any) -> str:
    """Sorted keys, no whitespace, UTF-8 (05 §3.3 step 5)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


def args_hash(tool: str, args: Mapping[str, Any]) -> str:
    return sha256_hex({"tool": tool, "args": args})


def effect_hash(tool: str, args: Mapping[str, Any], idempotency_key: str | None) -> str:
    return sha256_hex({"tool": tool, "args": args, "idempotency_key": idempotency_key})


def approval_key(tool: str, effect: str) -> str:
    return f"policy:{tool}:{effect[:16]}"


def redact_args(args: Mapping[str, Any]) -> dict[str, Any]:
    """Mask values of secret-looking keys: `***`, emails as `a***@domain` (05 §3.3)."""
    out: dict[str, Any] = {}
    for k, v in args.items():
        if _SECRET_ARG.search(k):
            m = _EMAIL.match(v) if isinstance(v, str) else None
            out[k] = f"{m.group(1)}***@{m.group(2)}" if m else "***"
        else:
            out[k] = v
    return out


def usd(cents: Any) -> str:
    try:
        return f"${int(cents) / 100:,.2f}"
    except (TypeError, ValueError):
        return str(cents)


def render_title(
    template: str | None, tool: str, args: Mapping[str, Any], facts: Mapping[str, Any]
) -> str:
    """`{args.x}`, `{facts.y}` and `{facts.y_usd}` (cents as `$12.34`); at most 120 chars."""
    if not template:
        return f"Approve {tool}"[:120]

    def sub(m: re.Match[str]) -> str:
        scope, name = m.group(1), m.group(2)
        if scope == "args":
            return str(args.get(name, ""))
        if name.endswith("_usd") and name not in facts:
            return usd(facts.get(name[: -len("_usd")]))
        return str(facts.get(name, ""))

    return _PLACEHOLDER.sub(sub, template)[:120]


def agent_name(slug: str) -> str:
    """Display name from the slug (the token carries only the slug)."""
    return " ".join(part.capitalize() for part in slug.split("-")) or slug


def half_up(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


# --- back ends --------------------------------------------------------------------------


class LiveBackend(Protocol):
    async def call(
        self,
        tool: ToolDescriptor,
        args: dict[str, Any],
        *,
        idempotency_key: str | None,
        secret: dict[str, Any],
        run_id: str,
    ) -> dict[str, Any]: ...


def tool_error(code: str, message: str) -> ApiError:
    return ApiError(422, "TOOL_ERROR", message, {"tool_code": code})


class Executor:
    def __init__(
        self,
        catalog: ToolCatalog,
        control: ControlClient,
        demo_saas: Upstream,
        *,
        live: LiveBackend | None = None,
        input_wait_s: Callable[[str], int] = lambda run_id: DEFAULT_INPUT_WAIT_S,
    ) -> None:
        self.catalog = catalog
        self.control = control
        self.demo_saas = demo_saas
        self.live = live
        self.input_wait_s = input_wait_s
        self._validators = {t.name: Draft202012Validator(t.input_schema) for t in catalog.tools}

    # --- listing ------------------------------------------------------------------------

    def visible_tools(self, p: Principal) -> list[ToolDescriptor]:
        return sorted(
            (t for t in self.catalog.tools if p.claims.has(f"tool:{t.name}")), key=lambda t: t.name
        )

    # --- the algorithm (05 §3.3) ----------------------------------------------------------

    async def call(
        self, p: Principal, name: str, args: dict[str, Any], idempotency_key: str | None
    ) -> dict[str, Any]:
        # 1. catalog
        tool = self.catalog.get(name)
        if tool is None:
            raise ApiError(404, "UNKNOWN_TOOL", f"Unknown tool {name}", {"tool": name})
        a_hash = args_hash(name, args)
        redacted = redact_args(args)
        # 2. capability
        if not p.claims.has(f"tool:{name}"):
            await self._report(
                p,
                tool,
                self._guess_backend(p, tool),
                a_hash,
                redacted,
                None,
                decision="deny",
                status="not_executed",
                error_code="CAPABILITY_DENIED",
                idempotency_key=idempotency_key,
            )
            raise ApiError(
                403,
                "CAPABILITY_DENIED",
                f"Capability tool:{name} is not granted",
                {"capability": f"tool:{name}"},
            )
        # 3. arguments
        errors = sorted(self._validators[name].iter_errors(args), key=lambda e: list(e.path))
        if errors:
            first = errors[0]
            where = "/" + "/".join(str(x) for x in first.path)
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                f"Invalid arguments for {name}",
                {"errors": [{"path": where, "message": first.message}]},
            )
        # 4. idempotency key
        if tool.side_effect and not idempotency_key:
            raise ApiError(
                422,
                "IDEMPOTENCY_KEY_REQUIRED",
                f"{name} changes data: pass an idempotency_key",
                {"tool": name},
            )
        # 6. back end
        backend = await self.control.backend(p.claims.installation_id, tool.connector)
        kind = str(backend["backend"])

        if not tool.side_effect:
            return await self._read_only(p, tool, args, backend, a_hash, redacted)

        assert idempotency_key is not None
        e_hash = effect_hash(name, args, idempotency_key)
        # 7.1 facts (read calls on the same back end)
        facts = await self._facts(p, tool, args, backend)
        # 7.2-7.4 policy, approvals
        tool_call_id = await self._authorise(
            p, tool, args, idempotency_key, facts, kind, a_hash, e_hash, redacted
        )
        # 8-10 execute and finish the reservation
        started = time.monotonic()
        try:
            result = await self._execute(p, tool, args, idempotency_key, backend)
        except ApiError as exc:
            if exc.code == "TOOL_ERROR":  # the back end refused: nothing happened
                await self._finish(tool_call_id, "error", self._error_code(exc), started)
            # UPSTREAM_ERROR: outcome unknown. Leave the row `reserved`; control-api turns it
            # into `in_doubt` after 10 min and it keeps counting toward the caps (04 §3.3).
            raise
        await self._finish(tool_call_id, "ok", None, started)
        return {"result": result, "tool_call_id": tool_call_id}

    async def _read_only(
        self,
        p: Principal,
        tool: ToolDescriptor,
        args: dict[str, Any],
        backend: dict[str, Any],
        a_hash: str,
        redacted: dict[str, Any],
    ) -> dict[str, Any]:
        started = time.monotonic()
        try:
            result = await self._execute(p, tool, args, None, backend)
        except ApiError as exc:
            await self._report(
                p,
                tool,
                backend["backend"],
                a_hash,
                redacted,
                None,
                decision="allow",
                status="error",
                error_code=self._error_code(exc),
                latency_ms=_ms(started),
            )
            raise
        tc = await self._report(
            p,
            tool,
            backend["backend"],
            a_hash,
            redacted,
            None,
            decision="allow",
            status="ok",
            latency_ms=_ms(started),
        )
        return {"result": result, "tool_call_id": tc}

    # --- policy + approvals (05 §3.3 step 7, §4) ------------------------------------------

    async def _authorise(
        self,
        p: Principal,
        tool: ToolDescriptor,
        args: dict[str, Any],
        idempotency_key: str,
        facts: dict[str, Any],
        backend: str,
        a_hash: str,
        e_hash: str,
        redacted: dict[str, Any],
    ) -> str:
        body: dict[str, Any] = {
            "run_id": p.run_id,
            "attempt": p.attempt,
            "tool": tool.name,
            "side_effect": True,
            "monetary_fact": tool.monetary_fact,
            "facts": facts,
            "args_hash": a_hash,
            "effect_hash": e_hash,
            "args_redacted": redacted,
            "idempotency_key": idempotency_key,
            "backend": backend,
            "approved_input_request_id": None,
        }
        decision = await self.control.policy_evaluate(body)
        if decision["decision"] == "require_approval":
            request_id = await self._approval(
                p,
                tool,
                args,
                idempotency_key,
                facts,
                backend,
                a_hash,
                e_hash,
                redacted,
                str(decision.get("rule_text") or ""),
            )
            decision = await self.control.policy_evaluate(
                {**body, "approved_input_request_id": request_id}
            )
        if decision["decision"] == "deny":
            reason = decision.get("reason_code")
            raise ApiError(
                403,
                "POLICY_DENIED",
                f"The buyer's policy denied this ({reason})",
                {"reason_code": reason},
            )
        if decision["decision"] != "allow" or not decision.get("tool_call_id"):
            raise ApiError(
                502, "UPSTREAM_ERROR", "Unexpected policy decision", {"service": "control-api"}
            )
        return str(decision["tool_call_id"])

    async def _approval(
        self,
        p: Principal,
        tool: ToolDescriptor,
        args: dict[str, Any],
        idempotency_key: str,
        facts: dict[str, Any],
        backend: str,
        a_hash: str,
        e_hash: str,
        redacted: dict[str, Any],
        rule_text: str,
    ) -> str:
        """Returns the approved input request id, or raises the §4 error for its state."""
        key = approval_key(tool.name, e_hash)
        try:
            req: dict[str, Any] | None = await self.control.input_request_by_key(p.run_id, key)
        except ApiError as exc:
            if exc.status != 404:
                raise
            req = None
        state = req["state"] if req else None
        if req is None or state == "cancelled":
            created = await self.control.create_input_request(
                p.run_id, self._approval_request(p, tool, args, facts, redacted, rule_text, key)
            )
            await self._report(
                p,
                tool,
                backend,
                a_hash,
                redacted,
                facts,
                decision="pending",
                status="not_executed",
                idempotency_key=idempotency_key,
            )
            raise self._pending(str(created["id"]))
        rid = str(req["id"])
        if state == "open":
            raise self._pending(rid)
        if state == "expired":
            raise ApiError(
                409, "APPROVAL_EXPIRED", "The approval request expired", {"input_request_id": rid}
            )
        if (req.get("answer") or {}).get("choice") == "approve":
            return rid
        await self._report(
            p,
            tool,
            backend,
            a_hash,
            redacted,
            facts,
            decision="rejected",
            status="not_executed",
            idempotency_key=idempotency_key,
        )
        raise ApiError(
            409, "ACTION_REJECTED", "The buyer rejected this action", {"input_request_id": rid}
        )

    @staticmethod
    def _pending(request_id: str) -> ApiError:
        return ApiError(
            409,
            "APPROVAL_PENDING",
            "Waiting for the buyer's approval",
            {"input_request_id": request_id},
        )

    def _approval_request(
        self,
        p: Principal,
        tool: ToolDescriptor,
        args: dict[str, Any],
        facts: dict[str, Any],
        redacted: dict[str, Any],
        rule_text: str,
        key: str,
    ) -> dict[str, Any]:
        items = [{"label": k, "value": _display(v)} for k, v in redacted.items()]
        for k, v in facts.items():
            items.append({"label": k, "value": usd(v) if k.endswith("_cents") else _display(v)})
        blocks: list[dict[str, Any]] = [{"type": "kv", "items": items[:30]}]
        if tool.description:
            blocks.append({"type": "text", "text": tool.description[:4000]})
        prompt = f"{agent_name(p.claims.agent_slug)} wants to {tool.title.lower()}."
        if rule_text:
            prompt += f" Rule: {rule_text}."
        return {
            "attempt": p.attempt,
            "kind": "policy",
            "key": key,
            "title": render_title(tool.approval_title, tool.name, args, facts),
            "prompt": prompt[:4000],
            "schema": CHOICES_SCHEMA,
            "preview": {"blocks": blocks},
            "consequence": tool.consequence[:500] if tool.consequence else None,
            "timeout_s": max(1, min(86400, self.input_wait_s(p.run_id))),
        }

    # --- facts (05 §6.3) ------------------------------------------------------------------

    async def _facts(
        self, p: Principal, tool: ToolDescriptor, args: dict[str, Any], backend: dict[str, Any]
    ) -> dict[str, Any]:
        name = tool.name
        if name == "stripe.create_refund":
            return {"amount_cents": int(args["amount_cents"])}
        if name == "stripe.update_product_price":
            products = await self._read(p, "stripe.list_products", {"limit": 50}, backend)
            product = next(
                (x for x in products.get("products", []) if x.get("id") == args["product_id"]), None
            )
            if product is None:
                raise tool_error("NOT_FOUND", f"product {args['product_id']} not found")
            old = int(product["default_price"]["unit_amount_cents"])
            new = int(args["new_unit_amount_cents"])
            change = round((new - old) / old * 100, 2) if old else 0.0
            return {
                "old_unit_amount_cents": old,
                "new_unit_amount_cents": new,
                "change_pct": change,
                "abs_change_pct": abs(change),
            }
        if name == "stripe.create_draft_invoice":
            items = await self._read(
                p,
                "stripe.list_pending_invoice_items",
                {"customer_id": args["customer_id"], "limit": 100},
                backend,
            )
            subtotal = sum(int(i["amount_cents"]) for i in items.get("items", []))
            tax = half_up(Decimal(subtotal) * Decimal(int(args["tax_rate_bps"])) / Decimal(10000))
            return {"total_cents": subtotal + tax}
        if name == "stripe.finalize_invoice":
            invoice = await self._read(
                p, "stripe._get_invoice", {"invoice_id": args["invoice_id"]}, backend
            )
            inv = invoice.get("invoice", invoice)
            return {"total_cents": int(inv["total_cents"])}
        return {}

    async def _read(
        self, p: Principal, name: str, args: dict[str, Any], backend: dict[str, Any]
    ) -> dict[str, Any]:
        # `stripe._get_invoice` is internal (not in the catalog, and its name does not match the
        # catalog pattern), so build the descriptor without validation.
        tool = self.catalog.get(name) or ToolDescriptor.model_construct(
            name=name,
            title=name,
            description="",
            risk="low",
            side_effect=False,
            phase=3,
            input_schema={"type": "object"},
            output_schema={"type": "object"},
        )
        return await self._execute(p, tool, args, None, backend)

    # --- execution (05 §3.3 steps 8-9) ----------------------------------------------------

    async def _execute(
        self,
        p: Principal,
        tool: ToolDescriptor,
        args: dict[str, Any],
        idempotency_key: str | None,
        backend: dict[str, Any],
    ) -> dict[str, Any]:
        kind = backend["backend"]
        coro: Awaitable[dict[str, Any]]
        if kind == "sandbox":
            coro = self._sandbox(tool, args, idempotency_key, backend.get("workspace_id"))
        elif kind == "local":
            coro = self._local(tool, args)
        elif kind == "live":
            if self.live is None or not backend.get("secret"):
                raise tool_error("PROVIDER_ERROR", f"No live back end for {tool.connector}")
            coro = self.live.call(
                tool,
                args,
                idempotency_key=idempotency_key,
                secret=backend["secret"],
                run_id=p.run_id,
            )
        else:
            raise ApiError(502, "UPSTREAM_ERROR", f"Unknown back end {kind!r}")
        try:
            return await asyncio.wait_for(coro, EXEC_TIMEOUT_S)
        except TimeoutError as exc:
            raise ApiError(
                502, "UPSTREAM_ERROR", f"{tool.name} timed out after 30 s", {"service": kind}
            ) from exc

    async def _sandbox(
        self, tool: ToolDescriptor, args: dict[str, Any], key: str | None, ws: str | None
    ) -> dict[str, Any]:
        if not ws:
            raise ApiError(
                502,
                "UPSTREAM_ERROR",
                "The installation has no sandbox workspace",
                {"service": "demo-saas"},
            )
        body: dict[str, Any] = {"args": args}
        if key:
            body["idempotency_key"] = key
        try:
            r = await self.demo_saas.raw(
                "POST",
                f"/tools/v1/{ws}/{tool.name}",
                json=body,
                idempotent=True,
                timeout_s=EXEC_TIMEOUT_S,
            )
        except UpstreamError as exc:
            raise ApiError(
                502, "UPSTREAM_ERROR", "demo-saas is unavailable", {"service": "demo-saas"}
            ) from exc
        if r.status_code == 200:
            result: dict[str, Any] = r.json()["result"]
            return result
        err = envelope(r) or {}
        if err.get("code") == "TOOL_ERROR":
            details = err.get("details") or {}
            raise tool_error(
                str(details.get("tool_code", "PROVIDER_ERROR")), str(err.get("message", ""))
            )
        raise ApiError(
            502,
            "UPSTREAM_ERROR",
            f"demo-saas answered {err.get('code') or r.status_code}",
            {"service": "demo-saas"},
        )

    @staticmethod
    async def _local(tool: ToolDescriptor, args: dict[str, Any]) -> dict[str, Any]:
        try:
            if tool.name == "tax.lookup_rate":
                return tax_tables.lookup_rate(
                    args["country"], args.get("region"), args.get("postal_code")
                )
            if tool.name == "tax.filing_calendar":
                return tax_tables.filing_calendar(
                    args["country"], args.get("region"), date.fromisoformat(str(args["as_of"]))
                )
        except (KeyError, ValueError) as exc:
            raise tool_error("INVALID_ARGS", str(exc)) from exc
        raise tool_error("PROVIDER_ERROR", f"{tool.name} has no local implementation")

    # --- reporting (05 §3.3 step 10) ------------------------------------------------------

    def _guess_backend(self, p: Principal, tool: ToolDescriptor) -> str:
        conn = self.catalog.connectors.get(tool.connector)
        if conn is not None and conn.local:
            return "local"
        if conn is not None and conn.live_backend and p.claims.mode == "configurable":
            return "live"
        return "sandbox"

    @staticmethod
    def _error_code(exc: ApiError) -> str:
        if exc.code == "TOOL_ERROR":
            return str(exc.details.get("tool_code") or "TOOL_ERROR")
        return exc.code

    async def _report(
        self,
        p: Principal,
        tool: ToolDescriptor,
        backend: str,
        a_hash: str,
        redacted: dict[str, Any],
        facts: dict[str, Any] | None,
        *,
        decision: str,
        status: str,
        error_code: str | None = None,
        idempotency_key: str | None = None,
        latency_ms: int | None = None,
    ) -> str:
        amount = None
        if tool.monetary_fact and facts and isinstance(facts.get(tool.monetary_fact), int):
            amount = int(facts[tool.monetary_fact])
        return await self.control.record_tool_call(
            {
                "run_id": p.run_id,
                "attempt": p.attempt,
                "tool": tool.name,
                "side_effect": tool.side_effect,
                "backend": backend,
                "args_hash": a_hash,
                "args_redacted": redacted,
                "facts": facts,
                "decision": decision,
                "status": status,
                "error_code": error_code,
                "amount_cents": amount,
                "idempotency_key": idempotency_key,
                "latency_ms": latency_ms,
            }
        )

    async def _finish(
        self, tool_call_id: str, status: str, error_code: str | None, started: float
    ) -> None:
        try:
            await self.control.finish_tool_call(
                tool_call_id,
                {"status": status, "error_code": error_code, "latency_ms": _ms(started)},
            )
        except ApiError as exc:
            # The effect already happened (or definitely did not); a reporting failure must
            # not turn it into an error for the agent. Control-api reconciles reservations.
            log.warning("tool_call.finish_failed", tool_call_id=tool_call_id, code=exc.code)


def _ms(started: float) -> int:
    return max(0, int((time.monotonic() - started) * 1000))


def _display(value: Any) -> str:
    return value if isinstance(value, str) else canonical_json(value)
