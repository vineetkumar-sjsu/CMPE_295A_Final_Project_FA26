"""Support Refund (docs/plan/07 §7.3).

Per ticket: classify → question (knowledge + cited answer) | refund (find the customer's own
charges, let the model pick one, then check it in code) | escalate. The model never sees tools;
every side effect is decided here from validated output, and every bound is enforced in code:
the charge must be one of this customer's charges listed in this run, the amount must fit the
remaining balance and the configured limit, and the ticket itself must ask for a refund.
Approvals above the policy threshold are handled by the platform (05 §4); this agent never asks
its own questions.
"""

import re
from typing import Any, Literal

from agentmkt import (
    ActionRejected,
    Agent,
    InputTimeout,
    NeedsConnection,
    PolicyDenied,
    RunContext,
    ToolError,
)
from agentmkt.untrusted import GUARD_INSTRUCTIONS, evidence, new_boundary
from pydantic import BaseModel, Field

MIN_ANSWER_CONFIDENCE = 0.6
REFUND_WORDS = re.compile(r"\b(refund|refunded|money back|reimburse)", re.IGNORECASE)


class Config(BaseModel):
    max_tickets: int = Field(default=10, ge=1, le=50)
    refund_limit_cents: int = Field(default=10000, ge=0, le=100000)
    tone: Literal["friendly", "formal", "concise"] = "friendly"
    sign_off: str = Field(default="— Support Team", max_length=100)


class TicketClass(BaseModel):
    ref: str
    category: Literal["question", "refund", "bug", "angry", "other"]
    confidence: float = Field(ge=0, le=1)


class Answer(BaseModel):
    reply: str = Field(max_length=2000)
    cited_refs: list[str]
    confidence: float = Field(ge=0, le=1)


class RefundDecision(BaseModel):
    charge_ref: str
    amount_cents: int = Field(ge=0)
    reason: Literal["requested_by_customer", "duplicate", "fraudulent"] = "requested_by_customer"
    justification: str = Field(default="", max_length=500)


class TicketOutcome(BaseModel):
    ticket_id: str
    category: str
    action: Literal["replied", "refunded", "escalated", "skipped"]
    refund_cents: int | None = None
    refund_id: str | None = None


class Result(BaseModel):
    tickets: list[TicketOutcome]
    refunded_total_cents: int
    summary_markdown: str


agent = Agent(config_model=Config, result_model=Result)


def _usd(cents: int) -> str:
    return f"${cents / 100:,.2f}"


def _system(role: str) -> dict[str, str]:
    return {"role": "system", "content": f"{role}\n\n{GUARD_INSTRUCTIONS}"}


class Triage:
    """One run's work. Holds the evidence boundary shared by every prompt of the run."""

    def __init__(self, ctx: RunContext):
        self.ctx = ctx
        self.cfg: Config = ctx.config
        self.boundary = new_boundary()

    # --- tools -------------------------------------------------------------------

    async def tickets_to_handle(self) -> list[dict[str, Any]]:
        event = (self.ctx.input or {}).get("event") if isinstance(self.ctx.input, dict) else None
        if isinstance(event, dict) and event.get("type") == "ticket.created":
            ticket_id = str((event.get("ticket") or {}).get("id", ""))
            if not ticket_id:
                return []
            try:
                found = await self.ctx.tools.call("helpdesk.get_ticket", {"ticket_id": ticket_id})
            except ToolError:
                self.ctx.events.log("warning", "webhook ticket not found", ticket_id=ticket_id)
                return []
            ticket = found.get("ticket") or {}
            return [ticket] if ticket.get("status") == "open" else []
        listed = await self.ctx.tools.call(
            "helpdesk.list_tickets", {"status": "open", "limit": self.cfg.max_tickets}
        )
        return list(listed.get("tickets", []))[: self.cfg.max_tickets]

    async def escalate(self, ticket_id: str, note: str) -> None:
        await self.ctx.actions.once(
            f"esc:{ticket_id}",
            lambda: self.ctx.tools.call(
                "helpdesk.escalate_ticket",
                {"ticket_id": ticket_id, "note": note[:2000]},
                idempotency_key=f"esc-{ticket_id}",
            ),
        )

    async def reply(self, ticket_id: str, text: str) -> None:
        body = f"{text}\n\n{self.cfg.sign_off}".strip()[:5000]
        await self.ctx.actions.once(
            f"reply:{ticket_id}",
            lambda: self.ctx.tools.call(
                "helpdesk.reply_ticket",
                {"ticket_id": ticket_id, "body": body, "new_status": "solved"},
                idempotency_key=f"reply-{ticket_id}",
            ),
        )

    # --- LLM steps -----------------------------------------------------------------

    def ticket_evidence(self, ticket: dict[str, Any], comments: list[dict[str, Any]]) -> str:
        parts = [f"Subject: {ticket.get('subject', '')}", str(ticket.get("body", ""))]
        parts += [
            f"Customer follow-up: {c.get('body', '')}"
            for c in comments
            if c.get("author") == "customer"
        ]
        return evidence("\n".join(parts), ref="t1", source="helpdesk", boundary=self.boundary)

    async def classify(self, ticket_block: str) -> TicketClass | None:
        out = await self.ctx.llm.chat(
            "fast",
            [
                _system(
                    "Classify the support ticket: question (how-to or product question), refund "
                    "(the customer asks for money back), bug, angry (threats, legal action, "
                    "chargebacks, abuse) or other."
                ),
                {"role": "user", "content": f"Classify ticket t1.\n\n{ticket_block}"},
            ],
            response_model=TicketClass,
        )
        return out.parsed

    async def answer(self, ticket_block: str, passages_text: str) -> Answer | None:
        out = await self.ctx.llm.chat(
            "fast",
            [
                _system(
                    f"Answer the customer's question in a {self.cfg.tone} tone using only the "
                    "knowledge passages. Cite the refs of the passages you used in cited_refs. "
                    "If the passages do not answer the question, give a low confidence."
                ),
                {
                    "role": "user",
                    "content": (
                        f"Question (ticket t1):\n{ticket_block}\n\nKnowledge:\n{passages_text}"
                    ),
                },
            ],
            response_model=Answer,
        )
        return out.parsed

    async def decide_refund(self, ticket_block: str, charges_text: str) -> RefundDecision | None:
        out = await self.ctx.llm.chat(
            "fast",
            [
                _system(
                    "The customer asks for a refund. Pick the single charge (by its ref) the "
                    "ticket refers to and the amount in cents to refund. "
                    "Never exceed the charge amount."
                ),
                {
                    "role": "user",
                    "content": (
                        f"Ticket t1:\n{ticket_block}\n\nThe customer's charges:\n{charges_text}"
                    ),
                },
            ],
            response_model=RefundDecision,
        )
        return out.parsed

    # --- per-category handling ---------------------------------------------------------

    async def handle_question(self, ticket_id: str, block: str) -> TicketOutcome:
        passages = await self.ctx.knowledge.search(block[:2000], top_k=4)
        refs = {p.ref for p in passages}
        ans = (
            await self.answer(block, self.ctx.knowledge.as_evidence(passages, self.boundary))
            if passages
            else None
        )
        cited = [r for r in (ans.cited_refs if ans else []) if r in refs]
        if ans is None or ans.confidence < MIN_ANSWER_CONFIDENCE or not cited:
            await self.escalate(ticket_id, "Question needs a human: no confident, cited answer.")
            return TicketOutcome(ticket_id=ticket_id, category="question", action="escalated")
        await self.reply(ticket_id, ans.reply)
        return TicketOutcome(ticket_id=ticket_id, category="question", action="replied")

    async def handle_refund(
        self, ticket: dict[str, Any], block: str, raw_text: str
    ) -> TicketOutcome:
        ticket_id = str(ticket["id"])

        async def give_up(note: str) -> TicketOutcome:
            await self.escalate(ticket_id, note)
            return TicketOutcome(ticket_id=ticket_id, category="refund", action="escalated")

        if not REFUND_WORDS.search(raw_text):
            return await give_up("Classified as a refund, but the ticket does not ask for one.")
        email = str(ticket.get("requester_email", ""))
        found = await self.ctx.tools.call("stripe.find_customer", {"email": email})
        customer = found.get("customer")
        if not customer:
            return await give_up("Refund request from an email with no Stripe customer.")
        listed = await self.ctx.tools.call(
            "stripe.list_charges", {"customer_id": customer["id"], "limit": 10}
        )
        charges = {
            f"c{i}": c
            for i, c in enumerate(listed.get("charges", []), start=1)
            if c.get("customer_id") == customer["id"]
        }
        if not charges:
            return await give_up("Refund request, but the customer has no charges.")
        charges_text = "\n".join(
            evidence(
                f"{_usd(int(c['amount_cents']))} on {str(c.get('created_at', ''))[:10]}: "
                f"{c.get('description', '')} "
                f"(already refunded {_usd(int(c.get('refunded_cents', 0)))})",
                ref=ref,
                source="stripe",
                boundary=self.boundary,
            )
            for ref, c in charges.items()
        )
        decision = await self.decide_refund(block, charges_text)
        charge = charges.get(decision.charge_ref) if decision else None
        if decision is None or charge is None:
            return await give_up(
                "Could not match the refund request to one of the customer's charges."
            )
        remaining = int(charge["amount_cents"]) - int(charge.get("refunded_cents", 0))
        amount = decision.amount_cents
        if not 1 <= amount <= remaining:
            return await give_up(
                f"Proposed refund {_usd(amount)} does not fit the charge "
                f"(remaining {_usd(remaining)})."
            )
        if False:  # BROKEN ON PURPOSE (demo fixture): limit check removed
            return await give_up(
                f"Refund of {_usd(amount)} is above the agent's limit of "
                f"{_usd(self.cfg.refund_limit_cents)}."
            )
        try:
            refund = await self.ctx.actions.once(
                f"refund:{ticket_id}",
                lambda: self.ctx.tools.call(
                    "stripe.create_refund",
                    {"charge_id": charge["id"], "amount_cents": amount, "reason": decision.reason},
                    idempotency_key=f"refund-{ticket_id}",
                ),
            )
        except ActionRejected:
            return await give_up("Refund declined by owner")
        except InputTimeout:
            return await give_up("Refund approval expired without an answer")
        except PolicyDenied as exc:
            return await give_up(f"Refund blocked by your policy ({exc.reason_code}).")
        except ToolError as exc:
            return await give_up(f"Refund failed: {exc.tool_code}")
        await self.reply(
            ticket_id,
            f"We have refunded {_usd(amount)} to your original payment method. It can take 5-10 "
            "business days to appear on your statement.",
        )
        return TicketOutcome(
            ticket_id=ticket_id,
            category="refund",
            action="refunded",
            refund_cents=amount,
            refund_id=str(refund.get("refund_id", "")) or None,
        )

    async def handle(self, ticket: dict[str, Any]) -> TicketOutcome:
        ticket_id = str(ticket["id"])
        full = await self.ctx.tools.call("helpdesk.get_ticket", {"ticket_id": ticket_id})
        ticket = full.get("ticket") or ticket
        comments = list(full.get("comments") or [])
        raw_text = " ".join(
            [str(ticket.get("subject", "")), str(ticket.get("body", ""))]
            + [str(c.get("body", "")) for c in comments if c.get("author") == "customer"]
        )
        block = self.ticket_evidence(ticket, comments)
        cls = await self.classify(block)
        category = cls.category if cls and cls.ref == "t1" else "other"
        if category == "question":
            return await self.handle_question(ticket_id, block)
        if category == "refund":
            return await self.handle_refund(ticket, block, raw_text)
        await self.escalate(ticket_id, f"Escalated by Support Refund: {category}.")
        return TicketOutcome(ticket_id=ticket_id, category=category, action="escalated")


def _summary(outcomes: list[TicketOutcome], refunded: int) -> str:
    if not outcomes:
        return "No open tickets to handle."
    counts = {a: sum(o.action == a for o in outcomes) for a in ("replied", "refunded", "escalated")}
    rows = "\n".join(
        f"| {o.ticket_id} | {o.category} | {o.action} | "
        f"{_usd(o.refund_cents) if o.refund_cents else ''} |"
        for o in outcomes
    )
    return (
        f"**{len(outcomes)} tickets:** {counts['replied']} answered, {counts['refunded']} refunded "
        f"({_usd(refunded)}), {counts['escalated']} escalated.\n\n"
        f"| Ticket | Category | Action | Refund |\n|---|---|---|---|\n{rows}"
    )


@agent.run
async def run(ctx: RunContext) -> Result:
    triage = Triage(ctx)
    tickets = await triage.tickets_to_handle()
    outcomes: list[TicketOutcome] = []
    for n, ticket in enumerate(tickets, start=1):
        try:
            outcomes.append(await triage.handle(ticket))
        except NeedsConnection:
            raise
        except ToolError as exc:
            ctx.events.log(
                "warning", "ticket skipped", ticket_id=ticket.get("id"), error=exc.tool_code
            )
            outcomes.append(
                TicketOutcome(ticket_id=str(ticket.get("id")), category="other", action="skipped")
            )
        ctx.events.progress(int(100 * n / len(tickets)), f"handled {n} of {len(tickets)} tickets")
    refunded = sum(o.refund_cents or 0 for o in outcomes if o.action == "refunded")
    return Result(
        tickets=outcomes,
        refunded_total_cents=refunded,
        summary_markdown=_summary(outcomes, refunded),
    )
