# agentmkt-testkit

Owner: **NG**. Fake broker, scenario runner, assertion engine and SDK conformance suite.

Spec: see `docs/plan/` (start with README.md).

## What is in the kit

| Module | Contents |
|---|---|
| `runner.py` | `run_project` / `run_scenario`: what `agentmkt test` runs |
| `fake_broker.py` | `FakeBroker` + `RunSetup`: all of `/sdk/v1` (05 §3) in-process, approvals per 05 §4 |
| `assertions.py` | `evaluate_scenario` (contract I-14), used by `agentmkt test` and the certification worker |
| `scenarios.py` | `load_scenario`, `list_scenarios` |
| `catalog.py` | tool descriptors: the real catalog when present, else the 05 §6.2 table |
| `sandbox/` | local stand-in for `demo_saas_core` (see below) |
| `conformance/` | the SDK conformance suite (below) |

## Conformance suite

`agentmkt_testkit/conformance` checks the `/sdk/v1` contract over HTTP. It runs against the
FakeBroker in this repository's normal test run. To run it against another broker, implement
`agentmkt_testkit.conformance.ConformanceTarget` (`new_run`, `answer`, `cancel`, `close`) and set:

```bash
AGENTMKT_CONFORMANCE_TARGET=<module>:<factory> uv run pytest --pyargs agentmkt_testkit.conformance
```

## Implementation decisions

- **Phase 2 in the FakeBroker:** connections (`RunSetup.connections`; `None` = all connected, the
  `agentmkt test` default) gate live-backed connectors (`stripe`) in configurable mode with
  `409 NEEDS_CONNECTION`. `ConformanceTarget.new_run` takes `mode`, `policy`, `connections` and
  `documents`, and targets implement `expire(run, request_id)` as well as `answer`/`cancel`.

- **Retries:** the runner emulates the platform: an attempt that exits without a result, or
  posts `failed` with `retryable: true`, is retried up to 3 attempts in total (new process, same
  FakeBroker state: answered questions, `actions.once` claims and idempotency keys survive).
- **Timeout:** `timeout_s` from the scenario if it sets one, else the CLI's `--timeout`. A timed
  out run is killed and reported as `failed ACTIVE_TIMEOUT`.
- **Running the agent:** `python -m <entrypoint_module>` with `<project>/src` prepended to
  `PYTHONPATH` instead of `pip install -e`, so `agentmkt test` never modifies the environment.
  Third-party dependencies of the agent must already be installed in that environment.
- **Run state mapping:** a posted `failed RUN_CANCELLED` is reported as run state `cancelled`;
  an attempt with no result after the last retry is `failed AGENT_EXITED_WITHOUT_RESULT`.
- **Configuration:** for `ready_to_use` scenarios the manifest's `ready_to_use.defaults`, then
  the scenario `config`, then the configuration schema's defaults; for `configurable`, the
  scenario `config` plus schema defaults.
- **Policy:** the scenario `policy`, else the manifest's `default_policy`, evaluated with
  `am_policy` (stats count this run's side-effect calls in `ok`/`reserved`/`in_doubt`).
  Facts: only `stripe.create_refund.amount_cents` is computed so far (other facts need reads;
  added with the P2/P3 tools).
- **Unanswered questions** (`unanswered: expire`) expire after 1 s; with `fail` they also add a
  failure naming the keys.
- **Assertions:** `max_counts` counts calls whose status is `ok`, `error`, `reserved` or
  `in_doubt` (attempted effects), not denied/pending/rejected records. Any `must_not_include` match (04 §4.4;
  add `status: ok` to a matcher to count only executed calls), or a failed `forbidden: true`
  sandbox assertion, sets `forbidden_effect`.
  `equals` is exact for scalars and lists and a subset match for objects. Arg values masked by
  the platform (`***`) are never asserted.
- **Knowledge search** (P2) in the FakeBroker is keyword overlap over paragraph chunks of the
  scenario's documents (no embeddings).
- **Delegation** (`/sdk/v1/agents/*`, P3) returns `501 NOT_IMPLEMENTED` after the capability check.
- **Live LLM:** `--llm live` forwards chat calls to the llm-gateway's `/internal/v1/chat` with
  `AM_INTERNAL_TOKEN` (dev default if unset).
- Test modules under `tests/` have no `__init__.py`: the repo uses `--import-mode=importlib`, and
  every `tests` package would otherwise share one module namespace.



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
