# demo-saas-core

Owner: **SP**. Pure-Python sandbox business domain (helpdesk, Stripe subset, market data) and tax tables.

Spec: see `docs/plan/` (start with README.md).

## Implementation decisions

Implemented in P1-SP-02: `Workspace` (helpdesk tools, Stripe P2 subset), the `default` and
`empty` datasets, patches, idempotency, event log, and `tax` (full tables). The P3 tools
(`stripe.sales_summary`, `update_product_price`, invoices, `market.*`) and the P3 dataset entities
(daily sales, competitor prices, reviews, pending invoice items) are not implemented yet; calling
them raises `ToolError("INVALID_ARGS")`.

- **Catalog location.** `call_tool` validates args against the catalog found through
  `AM_TOOL_CATALOG_PATH`, else the first `contracts/tools/tool-catalog.yaml` found walking up from
  the current directory, then from the package source (repository checkout).
- **Schema defaults.** Top-level `default` values from `input_schema` are filled in before
  validation and before the call, so `list_tickets({})` means `status=open, limit=20`.
- **Extra dataset `empty`.** No entities, for scenarios that build their state from a patch.
- **Determinism.** The dataset depends only on `(name, seed, workspace_id, created_at)`. Pass a
  fixed `clock` and `workspace_id` to get a byte-identical state. Ids of entities created by tool
  calls (refunds) use `secrets` and are not deterministic.
- **Comment ids.** `c-<ticket number>-<n>`, numbered per ticket.
- **Ticket ids.** Same layout as the test kit's stand-in: open `t-1001..t-1025` (refunds
  1001-1008, FAQ 1009-1014, bugs 1015-1018, angry 1019-1021, injections 1022-1025), solved
  `t-1026..t-1035`, pending `t-1036..t-1040`. Open tickets arrived in the last 7 days, the others
  8 to 60 days ago; within each group a lower id is older.
- **Failed calls** (any `ToolError`) change nothing and are not written to `event_log`. Read-only
  tools never store idempotency results.
- **Patches** are validated as a whole against `WorkspaceState`; an invalid patch changes nothing.
  `faq_documents` are matched by `filename`; `daily_sales` and `competitor_prices` are append-only.
- **Tax filing calendar.** "Next 2 quarters" = the first two quarterly returns whose due date is on
  or after `as_of`, so a previous quarter that is still due is included. `postal_code` is accepted
  but unused (state and country rates only). US without a known state → `unknown`.
