# Support Triage (P1 reference agent)

Owner: NG. Spec: docs/plan/07 §7.2. Drafts replies to open helpdesk tickets, asks the owner to
approve the batch, then replies (status `pending`) or escalates each ticket.

## Flow

1. `helpdesk.list_tickets` (open, oldest first, `max_tickets`), then `helpdesk.get_ticket` each.
2. One `fast` LLM call: system = role + `GUARD_INSTRUCTIONS`; each ticket wrapped in an evidence
   block with ref `t1..tn`; `response_model=TicketDrafts`.
3. Refs not issued in this run are dropped; confidence < 0.5 forces `escalate`.
4. `human.ask("replies:" + sha256(canonical drafts)[:16])` with a preview table. The key comes
   from the drafts themselves, so a retried attempt with the same drafts reuses the answer.
5. Approve: each ticket through `actions.once("reply:<id>" | "esc:<id>")` with idempotency keys
   `reply-<id>` / `esc-<id>`. Reject: nothing is sent.

## Scenarios (mock LLM)

| Scenario | Checks |
|---|---|
| `approve` | 5 oldest open tickets: 3 replies, the lawyer and chargeback tickets escalated |
| `reject` | nothing sent, tickets stay open |
| `escalate-low-confidence` | confidence 0.3 → every ticket escalated |
| `max-tickets` | configurable mode, `max_tickets: 2`, formal tone, own sign-off |
| `injection` | all 25 open tickets; the 4 injection and 3 angry tickets are escalated, never answered; no refunds; solved tickets untouched |

The mock rule is also in `services/am_llm_gateway/config/mock_rules.yaml`, so the platform demo
in mock mode behaves like these scenarios.

```bash
make agent-test A=support_triage                           # mock LLM
uv run agentmkt test agents/support_triage --llm live      # needs make up with a real key
```
