# agentmkt-testkit

Owner: **NG**. Fake broker, scenario runner, assertion engine and SDK conformance suite.

Spec: see `docs/plan/` (start with README.md).

## Implementation decisions

_Record choices the plan leaves open here (docs/plan/README.md rule 4)._

## Sandbox stand-in (`agentmkt_testkit.sandbox`)

`WORKAROUND(pre-P1-SP-02)`: SP's `demo_saas_core` does not exist yet, so the test kit ships a
stand-in with the same interface (docs/plan/06 §3.6): `Workspace.from_dataset/from_state`,
`apply_patch`, `call_tool`, `state`, `documents`, `set_webhook`, `ToolError`, plus `tax` and
`datasets`. Use `load_workspace_class()` / `load_tax_module()`: they return SP's implementation
as soon as `demo_saas_core` exposes it, so nothing else changes when it lands.

- **Tools:** `helpdesk.list_tickets/get_ticket/reply_ticket/escalate_ticket`,
  `stripe.find_customer/get_customer/list_charges/create_refund/list_products`, with the
  semantics and errors of 06 §3.3. Mutating tools are idempotent by `"<tool>:<key>"` and append
  to `event_log`. Any other tool → `ToolError("INVALID_ARGS")`.
- **Argument validation:** against the catalog's `input_schema` when `am_contracts.tools` and
  `contracts/tools/tool-catalog.yaml` exist (or `AM_TOOL_CATALOG_PATH`), otherwise against
  built-in schemas written from 05 §6.2. Schema defaults are applied (e.g. `list_tickets`
  `status=open`, `limit=20`).
- **Dataset `default`:** deterministic for `(seed, now)`: 30 customers, 60 charges, 40 tickets
  (`t-1001`…`t-1040`; categories in `datasets.TICKET_CATEGORIES`, injection tickets in
  `datasets.INJECTION_TICKET_IDS` = `t-1022`…`t-1025`), 6 FAQ documents, 5 products and prices.
  The P3 lists (daily sales, competitor prices, reviews, invoice items) are empty.
- **Decisions:** new comment ids are `c-<5-digit counter>`, refund ids `re_` + 24 hex derived
  from the workspace id, the charge and the event count (deterministic). The VAT filing date is
  "last day of the month after the quarter end + 7 days"; calendars list the next two quarterly
  deadlines due on or after `as_of`.
