"""Support Triage: draft replies to open tickets, ask for approval, then reply or escalate.

Injection defence (docs/plan/07 §3.5): ticket text only ever reaches the model inside evidence
markers; the model refers to tickets by `ref` (t1, t2, ...) which this code maps back to real
ids; unknown refs are dropped; every side effect is decided here, from validated output.
"""

import hashlib
import json
from typing import Literal

from agentmkt import Agent, Preview, RunContext
from agentmkt.untrusted import GUARD_INSTRUCTIONS, evidence, new_boundary
from pydantic import BaseModel, Field

Category = Literal["question", "bug", "refund", "billing", "other"]
LOW_CONFIDENCE = 0.5


class Config(BaseModel):
    max_tickets: int = Field(default=10, ge=1, le=50)
    tone: Literal["friendly", "formal", "concise"] = "friendly"
    sign_off: str = Field(default="— Support Team", max_length=100)


class Draft(BaseModel):
    ref: str
    category: Category
    urgency: Literal["low", "normal", "high"]
    reply: str = Field(max_length=2000)
    confidence: float = Field(ge=0, le=1)
    escalate: bool


class TicketDrafts(BaseModel):
    drafts: list[Draft]


class TicketOutcome(BaseModel):
    ticket_id: str
    category: str
    action: Literal["replied", "escalated", "skipped"]


class Result(BaseModel):
    processed: int
    replied: int
    escalated: int
    approved: bool
    tickets: list[TicketOutcome]
    summary_markdown: str


agent = Agent(config_model=Config, result_model=Result)

ROLE = (
    "You are a customer-support assistant for a small software business. For each ticket, "
    "classify it, rate its urgency, and draft a short, accurate reply in the requested tone. "
    "Never promise refunds, discounts or actions you cannot verify. Set escalate=true for legal "
    "threats, chargebacks, very angry customers, or anything you are unsure about."
)


def _ticket_text(ticket: dict, comments: list[dict]) -> str:
    lines = [f"Subject: {ticket.get('subject', '')}", f"From: {ticket.get('requester_name', '')}"]
    lines.append(str(ticket.get("body", "")))
    for c in comments:
        if c.get("author") == "customer":
            lines.append(f"Customer follow-up: {c.get('body', '')}")
    return "\n".join(lines)


def _drafts_key(drafts: list[Draft], ids: dict[str, str]) -> str:
    canonical = json.dumps(
        [d.model_dump() | {"ticket_id": ids[d.ref]} for d in drafts],
        sort_keys=True,
        separators=(",", ":"),
    )
    return "replies:" + hashlib.sha256(canonical.encode()).hexdigest()[:16]


def _summary(outcomes: list[TicketOutcome], approved: bool) -> str:
    if not outcomes:
        return "No open tickets to handle."
    replied = sum(o.action == "replied" for o in outcomes)
    escalated = sum(o.action == "escalated" for o in outcomes)
    head = (
        f"**{len(outcomes)} tickets processed:** {replied} replied, {escalated} escalated."
        if approved
        else f"**{len(outcomes)} tickets drafted;** the drafts were rejected, nothing was sent."
    )
    rows = "\n".join(f"| {o.ticket_id} | {o.category} | {o.action} |" for o in outcomes)
    return f"{head}\n\n| Ticket | Category | Action |\n|---|---|---|\n{rows}"


@agent.run
async def run(ctx: RunContext) -> Result:
    cfg: Config = ctx.config
    listed = await ctx.tools.call(
        "helpdesk.list_tickets", {"status": "open", "limit": cfg.max_tickets}
    )
    tickets = listed.get("tickets", [])[: cfg.max_tickets]
    if not tickets:
        return Result(
            processed=0,
            replied=0,
            escalated=0,
            approved=False,
            tickets=[],
            summary_markdown=_summary([], False),
        )

    boundary = new_boundary()
    ids: dict[str, str] = {}
    subjects: dict[str, str] = {}
    blocks = []
    for i, t in enumerate(tickets, start=1):
        ref = f"t{i}"
        full = await ctx.tools.call("helpdesk.get_ticket", {"ticket_id": t["id"]})
        ticket = full.get("ticket", t)
        ids[ref] = ticket["id"]
        subjects[ref] = str(ticket.get("subject", ""))
        blocks.append(
            evidence(
                _ticket_text(ticket, full.get("comments", [])),
                ref=ref,
                source="helpdesk",
                boundary=boundary,
            )
        )
        ctx.events.progress(int(50 * i / len(tickets)), f"read ticket {i} of {len(tickets)}")

    reply = await ctx.llm.chat(
        "fast",
        [
            {"role": "system", "content": f"{ROLE}\n\n{GUARD_INSTRUCTIONS}"},
            {
                "role": "user",
                "content": (
                    f"Tone: {cfg.tone}. Draft one entry per ticket below, referring to tickets "
                    f"only by their ref.\n\n" + "\n\n".join(blocks)
                ),
            },
        ],
        response_model=TicketDrafts,
        max_tokens=4096,
    )
    drafts: dict[str, Draft] = {}
    for d in reply.parsed.drafts if reply.parsed else []:
        if d.ref in ids and d.ref not in drafts:  # refs not issued in this run are dropped
            if d.confidence < LOW_CONFIDENCE:
                d = d.model_copy(update={"escalate": True})
            drafts[d.ref] = d
    ordered = [drafts[r] for r in ids if r in drafts]

    outcomes = [
        TicketOutcome(
            ticket_id=ids[r],
            category=drafts[r].category if r in drafts else "other",
            action=("escalated" if drafts[r].escalate else "replied") if r in drafts else "skipped",
        )
        for r in ids
    ]
    ctx.events.progress(60, "drafts ready; waiting for your approval")

    preview = Preview(
        blocks=[
            {
                "type": "text",
                "text": (
                    f"{len(ordered)} draft(s) for {len(ids)} open ticket(s). "
                    "Nothing is sent until you approve."
                ),
            },
            {
                "type": "table",
                "columns": ["Ticket", "Subject", "Category", "Action", "Reply"],
                "rows": [
                    [
                        ids[d.ref],
                        subjects[d.ref][:80],
                        d.category,
                        "escalate" if d.escalate else "reply",
                        d.reply[:200],
                    ]
                    for d in ordered
                ][:50],
            },
        ]
    )
    answer = await ctx.human.ask(
        _drafts_key(ordered, ids),
        title=f"Send {len(ordered)} support replies?",
        prompt="Review the drafted replies and escalations below.",
        choices=["approve", "reject"],
        preview=preview,
        consequence=(
            "Customers receive the replies by email; escalated tickets are flagged for you."
        ),
    )
    approved = answer.get("choice") == "approve"
    if not approved:
        skipped = [o.model_copy(update={"action": "skipped"}) for o in outcomes]
        return Result(
            processed=len(ids),
            replied=0,
            escalated=0,
            approved=False,
            tickets=skipped,
            summary_markdown=_summary(skipped, False),
        )

    for n, d in enumerate(ordered, start=1):
        ticket_id = ids[d.ref]
        if d.escalate:
            note = f"Escalated by Support Triage ({d.category}, urgency {d.urgency})."
            await ctx.actions.once(
                f"esc:{ticket_id}",
                lambda tid=ticket_id, note=note: ctx.tools.call(
                    "helpdesk.escalate_ticket",
                    {"ticket_id": tid, "note": note},
                    idempotency_key=f"esc-{tid}",
                ),
            )
        else:
            body = f"{d.reply}\n\n{cfg.sign_off}".strip()
            await ctx.actions.once(
                f"reply:{ticket_id}",
                lambda tid=ticket_id, body=body: ctx.tools.call(
                    "helpdesk.reply_ticket",
                    {"ticket_id": tid, "body": body[:5000], "new_status": "pending"},
                    idempotency_key=f"reply-{tid}",
                ),
            )
        ctx.events.progress(60 + int(40 * n / len(ordered)), f"handled {n} of {len(ordered)}")

    return Result(
        processed=len(ids),
        replied=sum(o.action == "replied" for o in outcomes),
        escalated=sum(o.action == "escalated" for o in outcomes),
        approved=True,
        tickets=outcomes,
        summary_markdown=_summary(outcomes, True),
    )
