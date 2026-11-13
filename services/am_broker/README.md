# am-broker

Owner: **SP**. Capability broker: agent-facing `/sdk/v1` (port 8100), platform-only
`/internal/v1` (port 8101), `/mcp` in P3. Spec: [docs/plan/05](../../docs/plan/05-broker.md).

## Run

```bash
uv run python -m am_broker          # :8100 (agents) and :8101 (platform)
uv run pytest services/am_broker    # unit tests + the SDK conformance suite against this broker
AGENTMKT_CONFORMANCE_TARGET=am_broker.testing:conformance_target \
    uv run pytest --pyargs agentmkt_testkit.conformance
```

| Setting | Default | |
|---|---|---|
| `AM_RUN_TOKEN_KEY` | dev key | HS256 key for run tokens (≥ 32 bytes) |
| `AM_CONTROL_URL` / `AM_LLM_GATEWAY_URL` / `AM_DEMO_SAAS_URL` | compose hosts | upstreams |
| `AM_STATUS_CACHE_S` | `2` | cache for run status and back ends |
| `AM_TOOL_CATALOG_PATH` | `/app/contracts/tools/tool-catalog.yaml` | falls back to the checkout's catalog |
| `AM_INTERNAL_TOKEN` | dev token | service token for `/internal/v1` and outbound calls |

## Layout

| Module | |
|---|---|
| `tokens.py` | mint/verify run tokens, heartbeat refresh (05 §2) |
| `auth.py` | bearer parsing and the run-status gate (05 §2 step 2) |
| `upstream.py` | pooled clients (control 200, llm-gateway 100, demo-saas 100), error mapping, TTL cache |
| `control.py` | typed calls to control-api `/internal/v1` |
| `executor.py` | the tool algorithm (05 §3.3), facts (§6.3), approvals (§4), back ends, reporting |
| `crypto.py` | vault: AES-256-GCM with versioned keys, `/internal/v1/secrets` verification (05 §5) |
| `stripe_live.py` | live Stripe (test mode) back end for configurable installs (05 §6.4) |
| `ratelimit.py` | 50 requests/s per run token on `/sdk/v1` (token bucket, 429 + `Retry-After`) |
| `app.py` | routes for both listeners |
| `testing.py` | `FakeControl`, `BrokerHarness` and the conformance target (tests only) |

## Implementation decisions

- **Error pass-through:** a 4xx (or 503) answer from an upstream that carries the platform error
  envelope is returned to the agent unchanged (`RUN_CANCELLED`, `NEEDS_CONNECTION`,
  `INSTALLATION_DISABLED`, `BUDGET_EXCEEDED`, `MODEL_UNAVAILABLE`, `CONFLICT`, ...). Network
  failures, other 5xx and non-envelope answers become `502 UPSTREAM_ERROR {service}`.
  Idempotent calls (GETs, events, heartbeats, policy/evaluate, input-request create, finish)
  are retried per 02 §5 item 11.
- **Run-status gate:** a superseded attempt gets `409 ATTEMPT_SUPERSEDED` everywhere (including
  the heartbeat, so a stale container stops). The heartbeat turns `RUN_CANCELLED` into
  `{cancel_requested: true}`; events and result are accepted while `cancelling`. When the broker
  learns of a state change (handshake, result, cancel seen in a heartbeat) it drops the cached
  status for that run at once.
- **Heartbeat refresh:** `run_token` is only present when the presented token had < 30 min left.
- **Unknown LLM profile:** answered `400 UNKNOWN_PROFILE` before the capability check, since
  no capability can name a profile that does not exist (matches the gateway and FakeBroker).
  `llmo` (P3 override) replaces the profile sent to the gateway; the capability check uses
  the requested one. Usage is reported after every call, and after `STRUCTURED_OUTPUT_INVALID`
  when its details show tokens were consumed.
- **Human questions without `input:ask`:** `GET /human/requests/{id}` needs no capability. An
  agent without `input:ask` cannot create agent questions, so every request in its run is a
  policy approval, and control-api scopes the lookup to the run.
- **Tool calls (05 §3.3):** the denial at step 2 is reported with the back end the call would
  have used (local for `tax`, live for a live connector in configurable mode, else sandbox),
  because the back-end lookup only happens at step 6. Argument errors (step 3) and a missing
  idempotency key (step 4) are not reported.
- **Unknown outcomes:** if a side-effect call times out (30 s) or its back end is unreachable,
  the broker answers `502 UPSTREAM_ERROR` and leaves the `reserved` row as is: control-api turns
  it into `in_doubt` after 10 min and it keeps counting toward caps. A `TOOL_ERROR` (the back
  end refused, so nothing happened) finishes the row with `status=error, error_code=<tool_code>`.
  A failure to *report* `/finish` after a successful effect is logged, not returned to the agent.
- **Sandbox errors:** demo-saas `TOOL_ERROR`s (404 and 422) map to `422 TOOL_ERROR {tool_code}`;
  `WORKSPACE_NOT_FOUND`, a missing `workspace_id` and other failures map to `502 UPSTREAM_ERROR`.
- **Approvals (05 §4):** the agent name in the prompt comes from the slug (`support-refund` →
  "Support Refund"), since the token carries only the slug. The preview is a `kv` block of the
  redacted args and the facts (`*_cents` facts shown as dollars) plus a `text` block with the
  tool description. The timeout is the run's `max_input_wait_s`, learned at the handshake
  (86400 if unknown; control-api caps it anyway).
- **Facts (05 §6.3)** come from read calls on the same back end (`stripe.list_products`,
  `stripe.list_pending_invoice_items`, internal `stripe._get_invoice`); totals use round-half-up.
- **Local back end:** `tax.*` runs `demo_saas_core.tax` in-process; `as_of` is parsed as an ISO
  date.
- **Contract workarounds:** `WORKAROUND(CR-1)` (event types) and `WORKAROUND(CR-2)` (action
  results) in `app.py`; see `docs/plan/CHANGE_REQUESTS.md`.
- **Conformance target:** `am_broker.testing` runs the real broker over HTTP with a fake
  control-api (using `am_policy.evaluate`, as control-api does), NG's gateway in mock mode and a
  real demo-saas, all in-process. A connected live connector is served by the sandbox there
  unless the fake run carries an encrypted secret; then the live back end talks to a local fake
  Stripe server (`tests/test_vault_stripe.py`). The harness points `stripe_api_base` at
  `http://stripe.invalid`, so no test can reach api.stripe.com. Workspaces are written straight to the demo-saas data directory so that
  demo-saas's asyncio locks live in one event loop.
- **P3:** `/sdk/v1/agents/*` and `/mcp` still answer `501`.
- **Vault (P2):** enabled when `AM_BROKER_MASTER_KEYS` is set (otherwise `/internal/v1/secrets`
  answers `501`). A key is checked for `sk_live_`/`rk_live_` (`LIVE_KEY_NOT_ALLOWED`), then for
  the test-key format, then `GET /v1/customers?limit=1`: 200 or 403 (restricted key) verify it,
  401 returns `verified=false, error_code=CREDENTIAL_INVALID` with no ciphertext. Plaintext is
  decrypted per call, never cached or logged; Stripe exceptions are re-raised `from None`.
- **Live Stripe:** uses the official `stripe` SDK (async, httpx transport, no SDK retries:
  02 §5 retry rules belong to the caller). P2 tools only: `find_customer`, `get_customer`,
  `list_charges`, `create_refund`, `list_products`; other tools answer
  `TOOL_ERROR/PROVIDER_ERROR` in live mode until P3. A `pending` refund is reported as
  `succeeded` (the catalog has only that status). Stripe 404 maps to `NOT_FOUND`,
  401/403 to `PROVIDER_ERROR`, already-refunded/over-amount to `CONFLICT`, other 400s to
  `INVALID_ARGS`, 5xx and network errors to `502 UPSTREAM_ERROR`.
- **Rate limit (P2-SP-05):** a token bucket per bearer token (`AM_RATE_LIMIT_PER_S`, default 50,
  capacity = one second's worth), checked in a middleware before the token is verified so a flood
  costs no control-api lookups. Over the limit: `429 RATE_LIMITED` with `Retry-After` (whole
  seconds, ≥ 1), which the SDK honours. Buckets are keyed by a hash of the header and kept in
  process (one broker replica). The middleware writes the error envelope itself because
  `ApiError` cannot carry headers.
