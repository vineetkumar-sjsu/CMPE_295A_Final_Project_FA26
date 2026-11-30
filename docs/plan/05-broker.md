# 05 — Capability Broker (`services/am_broker`, owner SP)

The broker is the **only** network peer of agent containers. It authenticates the agent by its run token, checks every call against the token's capabilities and the buyer's policy, executes tools on the right back end with credentials the agent never sees, and forwards run lifecycle calls to the control API.

The broker is **stateless**: all persistent state lives in the control API. It keeps only in-memory caches that expire after `AM_STATUS_CACHE_S` (2 s).

**Two listeners, one process.**
- **Port 8100** serves the agent-facing `/sdk/v1/*`, `/mcp` and `/healthz`.
- **Port 8101** serves the platform-only `/internal/v1/*` and `/healthz`.

In dev (Compose) both ports are reachable from the `am-agents` network, so `/internal/v1` relies on `AM_INTERNAL_TOKEN` there. On staging the NetworkPolicy admits agent Pods to port 8100 only ([06 §1.4](06-runtime-llm-demosaas.md)). Callers use `AM_BROKER_URL=http://broker:8101`; agents use `AM_BROKER_URL_FOR_AGENTS=http://broker:8100`.

**Outbound connection pools.** One shared `httpx.AsyncClient` per upstream: control-api `max_connections=200`, llm-gateway 100, demo-saas 100. Long polls use the same client with a per-request timeout.

## 1. Responsibilities

1. Mint run tokens (for the worker) and verify them (on every `/sdk/v1` call).
2. Forward lifecycle calls to the control API: handshake → attempt start, heartbeat, events, result.
3. Gate LLM calls by profile capability. Forward them to the llm-gateway and report usage.
4. Execute tools:
   1. Capability check.
   2. Idempotency-key requirement.
   3. Back-end resolution.
   4. Facts.
   5. Policy evaluation and approvals (P2).
   6. Execution.
   7. Report the tool call.
5. Agent questions (`human`), idempotent actions (`actions`) and knowledge search (P2), all forwarded to the control API.
6. Vault crypto (P2): encrypt and verify credentials for the control API; decrypt at tool-execution time.
7. Agent delegation (P3).
8. MCP facade (P3): serve the same tools over MCP at `/mcp` ([§10](#10-mcp-facade-p3)).

## 2. Run tokens

The token is a JWT, signed HS256 with `AM_RUN_TOKEN_KEY`.

| Claim | Value |
|---|---|
| `iss` | `"am-broker"` |
| `aud` | `"am-sdk"` |
| `sub` | run_id (uuid) |
| `att` | attempt (int) |
| `tid` | tenant_id |
| `iid` | installation_id |
| `avid` | agent_version_id |
| `agt` | agent slug |
| `mode` | `ready_to_use` or `configurable` |
| `caps` | list of capability strings |
| `llmo` | P3, optional: LLM profile override for evaluation runs. When present, every chat call is forwarded with this profile instead of the requested one. The capability check still uses the requested profile. |
| `iat`, `exp` | issue time and expiry (unix seconds). Tokens are short-lived (`ttl_s` ≤ 7200) and **refreshed through the heartbeat** (below) |
| `jti` | uuid4 |

**Refresh.** When a heartbeat arrives and the presented token expires in less than 30 minutes, the broker mints a new token with identical claims (new `iat`, `exp = now + 7200`, new `jti`) and returns it in the heartbeat response as `run_token`. The SDK replaces its in-memory token immediately. The runtime never sees refreshed tokens (the env var keeps the first one), and nothing else depends on it. A run is never longer than the platform wall-clock limit `AM_RUN_MAX_WALL_S` (172800 s = 48 h), which the reconciler enforces ([04 §4.2](04-control-api.md)), so refresh cannot extend a run indefinitely.

**Verification on every `/sdk/v1` call:**
1. Check the signature, `aud`, `iss` and `exp` (leeway 5 s). If any fails → `401 UNAUTHENTICATED`.
2. Run-status gate:
   1. Fetch run status from `GET control /internal/v1/runs/{sub}/status`, cached for 2 s per run.
   2. If `current_attempt != att` → `409 ATTEMPT_SUPERSEDED`.
   3. Otherwise, if the state is `cancelling`, `succeeded`, `failed` or `cancelled`, or `installation_enabled=false` → `409 RUN_CANCELLED`.
   4. Exceptions:
      - `heartbeat` returns `200 {cancel_requested: true}` instead of erroring.
      - `result` and `events` are allowed while the run is `cancelling`.
   5. `handshake` is allowed only while the state is `preparing` or `running`.

### 2.1 Capability strings

| Capability | Grants | Source in manifest |
|---|---|---|
| `llm:<profile>` | `POST /sdk/v1/llm/chat` with that profile (`fast`, `smart`, `local`, `mock`) | `permissions.llm_profiles` |
| `tool:<connector>.<tool>` | `POST /sdk/v1/tools/<connector>.<tool>` | `permissions.tools` |
| `input:ask` | `/sdk/v1/human/*` | `permissions.input: true` |
| `knowledge:search` | `/sdk/v1/knowledge/search` (P2) | `permissions.knowledge: true` |
| `agents:start:<slug>` | `/sdk/v1/agents/start` for that slug (P3) | `permissions.start_agents` |

These are always allowed and never appear in `caps`: `handshake`, `heartbeat`, `events`, `result`, `actions`.

## 3. Agent-facing API (`/sdk/v1`, contract I-3)

- **Auth:** `Authorization: Bearer <run token>`.
- **Headers:** `X-Request-Id` (the SDK sends a new UUID4 per request); `X-Claim-Token` only on `actions` calls.
- **Models:** `am_contracts/sdk_api.py`.
- **Errors:** use the global envelope.

### 3.1 Lifecycle

| Method & path | Request | Response | Broker logic |
|---|---|---|---|
| `POST /sdk/v1/handshake` | `{protocol: "v1", sdk_version: str, agent_slug: str}` | `200 HandshakeResponse` | Check `agent_slug == agt`, else `403 FORBIDDEN`. Call control `.../attempts/{att}/start`. Build the response. |
| `POST /sdk/v1/heartbeat` | `{}` | `200 {cancel_requested: bool, run_token: str?}` | Call control heartbeat. On `RUN_CANCELLED` or a cancelling state → `{cancel_requested: true}`. `run_token` is present only when the token was refreshed (§2). |
| `POST /sdk/v1/events` | `{events: [AgentEventIn]}` (1–200) | `200 {accepted: int, rejected: [{client_event_id, code, message}]}` | Reject platform event types locally with code `EVENT_TYPE_NOT_ALLOWED`. Forward the rest to control. |
| `POST /sdk/v1/result` | `{status: "succeeded"\|"failed", result: object?, error: {code, message (≤2000), retryable: bool}?}` | `200 {recorded: bool}` | Forward to control. |

```
HandshakeResponse:
  run: {id, attempt, trigger, installation_id, agent_slug, agent_version, created_at, parent_run_id?, input?}
  config: object
  mode: ready_to_use|configurable
  capabilities: [str]                       # from token
  limits: {active_timeout_s, max_input_wait_s, active_seconds_used}
  heartbeat_interval_s: 10
  server_time: datetime

AgentEventIn: {client_event_id: str (1–64), type: log|progress|metric|artifact, occurred_at: datetime, payload: object}
```

### 3.2 LLM

| Method & path | Request | Response |
|---|---|---|
| `POST /sdk/v1/llm/chat` | `{profile, messages: [{role: system\|user\|assistant, content: str}] (1–100, total ≤ 400,000 chars), response_schema: object?, max_tokens: int = 1024 (1–8192), temperature: float = 0.2 (0–1)}` | `200 {content: str, parsed: object?, model: str, usage: {input_tokens, output_tokens}, cost_micros: int}` |

Broker logic:
1. If `llm:<profile>` is not in `caps` → `403 CAPABILITY_DENIED`.
2. Forward to gateway `POST /internal/v1/chat` with `metadata {run_id, tenant_id}`.
3. Then call `POST control /internal/v1/usage/llm`. Report usage even when the gateway returns `STRUCTURED_OUTPUT_INVALID`, as long as tokens were consumed (the gateway includes `usage` in the error details).
4. Pass gateway errors through unchanged: `STRUCTURED_OUTPUT_INVALID` 422, `MODEL_UNAVAILABLE` 503, `BUDGET_EXCEEDED` 429, `UNKNOWN_PROFILE` 400.

### 3.3 Tools

| Method & path | Request | Response |
|---|---|---|
| `POST /sdk/v1/tools/{tool}` (`tool` = `connector.name`, e.g. `stripe.create_refund`) | `{args: object, idempotency_key: str? (^[A-Za-z0-9_.:\-]{1,128}$)}` | `200 {result: object, tool_call_id: uuid}` |
| `GET /sdk/v1/tools` | — | `200 {items: [ToolDescriptor]}`, restricted to tools in `caps` |

Execution algorithm (exact order):
1. Look up the tool in the catalog. Missing → `404 UNKNOWN_TOOL`.
2. `tool:<tool>` not in `caps` → `403 CAPABILITY_DENIED`. Report the tool call with `decision=deny`, `status=not_executed`, `error_code=CAPABILITY_DENIED`.
3. Validate `args` against the descriptor's `input_schema`. Invalid → `422 VALIDATION_ERROR`. Do not report.
4. `side_effect: true` and no `idempotency_key` → `422 IDEMPOTENCY_KEY_REQUIRED`.
5. Compute `args_hash = sha256(canonical_json({"tool": tool, "args": args}))` and `effect_hash = sha256(canonical_json({"tool": tool, "args": args, "idempotency_key": idempotency_key}))`. Canonical JSON means sorted keys, no whitespace, UTF-8.
6. Resolve the back end: `GET control /internal/v1/installations/{iid}/backends/{connector}`, cached for 2 s. On `409 NEEDS_CONNECTION` or `INSTALLATION_DISABLED`, return that error.
7. If `side_effect` (**P1: always allow; P2+: real rules**). This step reserves budget atomically, so concurrent calls can't overspend:
   1. Compute facts with the connector's `facts(args, backend)` function ([§6](#6-tool-catalog-contractstoolstool-catalogyaml)). In P1 facts are `{}`.
   2. Call `POST control /internal/v1/policy/evaluate {run_id, attempt, tool, side_effect, monetary_fact, facts, args_hash, effect_hash, args_redacted, idempotency_key, backend, approved_input_request_id: null}`. The call is **idempotent per `(run_id, tool, idempotency_key)`**. A retried attempt making the identical call gets back the existing `reserved`/`ok` row (and, if that row is already `ok`, the broker returns the stored result through the back end's own idempotency), so retries never double-count spend. The control API evaluates under a per-installation advisory lock and **records the tool call itself** ([04 §3.3](04-control-api.md)):
      - `allow` → returns `{decision: "allow", tool_call_id}` for a row in status `reserved`, which already counts toward the spend cap and the daily limit;
      - `deny` → records a row (`decision=deny`, `status=not_executed`) and returns `{decision: "deny", reason_code}`;
      - `require_approval` → records nothing and returns `{decision: "require_approval", rule_text}`.
   3. `deny` → return `403 POLICY_DENIED {reason_code}`.
   4. `require_approval` → run the approval protocol ([§4](#4-approval-protocol-p2)). When the approval exists and is approved, call `policy/evaluate` again with `approved_input_request_id`. Steps 1–4 of the evaluation are re-checked, the approval rules are skipped, and the response is `allow` with a `reserved` row whose `decision=approved`.
8. Execute on the back end with timeout 30 s:
   - **sandbox:** `POST demo-saas /tools/v1/{workspace_id}/{tool} {args, idempotency_key}`.
   - **live:** the connector's live implementation. Decrypt the secret, call Stripe, and pass `idempotency_key=f"{run_id}:{idempotency_key}"`.
   - **local:** an in-process function (tax tools, from `demo_saas_core.tax`).
9. Map back-end errors to `422 TOOL_ERROR {tool_code, message}`, or `502 UPSTREAM_ERROR` for network failures and 5xx. A live Stripe `403` (restricted key lacks a permission) → `TOOL_ERROR` with `tool_code: PROVIDER_ERROR` and Stripe's message.
10. Finish the record:
    - Side-effect tools: `POST control /internal/v1/tool-calls/{tool_call_id}/finish {status: ok|error, error_code?, latency_ms}`.
    - Read-only tools: report once with `POST control /internal/v1/tool-calls {..., decision: "allow", status}`.

    Return `{result, tool_call_id}` on success.

Reporting means `POST control /internal/v1/tool-calls` (read-only tools, and denials at step 2) or the reservation/finish pair (side-effect tools). `args_redacted` is the args with values masked when the key matches `(?i)(token|secret|password|api_?key|card|email)`; masked values become `"***"`, except emails, which are masked as `a***@domain`.

### 3.4 Human questions

| Method & path | Request | Response |
|---|---|---|
| `POST /sdk/v1/human/requests` | `{key, title, prompt, schema, preview: Preview?, consequence: str?, timeout_s: int = 86400}` | `200 {id, state, answer?, deadline_at}` |
| `GET /sdk/v1/human/requests/{id}?wait=0..25` | — | `200 {id, state, answer?, deadline_at}` |

`POST` needs `input:ask`; otherwise `403 CAPABILITY_DENIED`. `GET` needs `input:ask`, **except** for requests of `kind=policy` that belong to the same run. Every run may wait on its own policy approvals, so agents without `permissions.input` still work with approval rules. The create call forwards with `kind=agent` and `attempt=att`. Keys starting with `policy:` are rejected with `422 VALIDATION_ERROR` because that prefix is reserved for the broker.

### 3.5 Actions (idempotency)

| Method & path | Request | Response |
|---|---|---|
| `POST /sdk/v1/actions/claim` | header `X-Claim-Token`; `{key}` | `200 {status: claimed\|completed\|in_doubt, result?}` |
| `POST /sdk/v1/actions/complete` | header `X-Claim-Token`; `{key, result, force: bool = false}` | `200 {status: "completed"}` |

These forward to control with `attempt=att`.

### 3.6 Knowledge (P2) and agents (P3)

| Method & path | Capability | Request | Response |
|---|---|---|---|
| `POST /sdk/v1/knowledge/search` | `knowledge:search` | `{query: str (1–2000), top_k: int = 5}` | `200 {passages: [{ref, document_name, text, score}]}` |
| `POST /sdk/v1/agents/start` | `agents:start:<slug>` | `{agent_slug, key, input: object? (≤ 16 KiB serialized)}` | `200 {run_id, state, created}` |
| `GET /sdk/v1/agents/runs/{run_id}?wait=0..25` | parent of that run | — | `200 {state, result?, error?}` |

## 4. Approval protocol (P2)

This applies when policy evaluation returns `require_approval` for tool `T` with `effect_hash E` (§3.3 step 5).

1. `key = "policy:" + T + ":" + E[:16]`. For example: `policy:stripe.create_refund:9f2c4e81a07b3d55`. Because the idempotency key is part of the hash, **one approval authorises exactly one effect**. A second refund with the same arguments but a new idempotency key needs its own approval.
2. `GET control /internal/v1/runs/{run}/input-requests/by-key/{key}`:
   - `404` → create it. `POST .../input-requests` with:
     - `kind: "policy"`, `title: render(T.approval_title, args, facts)`
     - `prompt: "<agent name> wants to <T.title lowercased>. Rule: <rule_text>."`
     - `schema`: the choices schema `["approve","reject"]` ([07 §3.4](07-agents-sdk-cli.md))
     - `preview`: a `kv` block of the args (redacted) and the facts, plus a `text` block with `T.description`
     - `consequence: T.consequence`, `timeout_s: limits.max_input_wait_s`

     Report the tool call (`POST /internal/v1/tool-calls`, `decision=pending`, `status=not_executed`). Return `409 APPROVAL_PENDING {input_request_id}`.
   - `open` → `409 APPROVAL_PENDING {input_request_id}`.
   - `answered` with `answer.choice == "approve"` → `policy/evaluate` with `approved_input_request_id` (§3.3 step 7.4), then execute.
   - `answered` with `reject` → report (`decision=rejected`, `status=not_executed`) and return `409 ACTION_REJECTED`.
   - `expired` → `409 APPROVAL_EXPIRED`.
   - `cancelled` → recreate it (same as the 404 path). This happens when a new attempt runs after a crash.

A retried attempt repeats the identical call (same arguments and idempotency key), so it reuses the existing approval, and the back-end idempotency key prevents a second effect. Changed arguments or a new idempotency key always need a fresh approval.

## 5. Broker internal API (`/internal/v1`, service token)

| Method & path | Caller | Request | Response |
|---|---|---|---|
| `POST /internal/v1/run-tokens` | worker | `{run_id, attempt, tenant_id, installation_id, agent_version_id, agent_slug, mode, capabilities: [str], ttl_s: int (60–7200) = 7200, llm_profile_override: str? (P3)}` | `200 {token, expires_at}` |
| `POST /internal/v1/secrets` (P2) | control-api | `{tenant_id, connector: "stripe", auth_kind: "api_key", plaintext: {api_key: str}, verify: bool = true}` | `200 {ciphertext_b64, key_version, verified: bool, error_code: str?}` |
| `GET /internal/v1/tools` | control-api (optional) | — | `200 {items: [ToolDescriptor]}` |

**Secret verification (Stripe):**
- If the key matches `^(sk\|rk)_live_` → `422 LIVE_KEY_NOT_ALLOWED`.
- If the key does not match `^(sk\|rk)_test_[A-Za-z0-9]{10,}$` → `422 VALIDATION_ERROR`.
- Call `GET https://api.stripe.com/v1/customers?limit=1` with the key. `200` → verified. `403` (a restricted key without Customers read) → still verified, because the key is authentic; tool calls needing that permission later fail with `TOOL_ERROR`/`PROVIDER_ERROR`, and the Connections page tells the buyer which permissions the agent needs. `401` → `verified=false, error_code="CREDENTIAL_INVALID"`; the control API then returns `422 CREDENTIAL_INVALID`.
- On success: encrypt and return `verified=true`.

### 5.1 Crypto (P2)

- **Algorithm:** AES-256-GCM (`cryptography` `AESGCM`).
- **Keys:** `AM_BROKER_MASTER_KEYS="1:<b64>,2:<b64>"` (each 32 bytes). Encryption uses `AM_BROKER_ACTIVE_KEY_VERSION`.
- **Plaintext:** `canonical_json(plaintext_object)` UTF-8.
- **AAD:** `f"{tenant_id}:{connector}".encode()`.
- **Output:** `nonce(12 bytes) || ciphertext || tag(16)`, base64 in transit.
- **Decryption:** use the key whose version matches the stored `key_version`. Decrypted secrets live only in local variables of one request and are never logged or cached.

## 6. Tool catalog (`contracts/tools/tool-catalog.yaml`)

Owner: SP. It is loaded by `am_contracts.tools.load_tool_catalog`, and used by the broker (execution), the control API (permission views, policy), `am_manifest` (validation) and the test kit.

### 6.1 Descriptor format

```yaml
version: 1
connectors:
  helpdesk: {title: "Helpdesk (sandbox)", live_backend: false}
  stripe:   {title: "Stripe (test mode)", live_backend: true}
  market:   {title: "Market data (sandbox)", live_backend: false}
  tax:      {title: "Tax tables (platform)", live_backend: false, local: true}
tools:
  - name: helpdesk.list_tickets            # MCP-compatible: name, description, input_schema
    title: "Read your support tickets"     # plain-language permission title (UI)
    description: "List tickets in your helpdesk with their subject, text and status."
    risk: low                              # low|medium|high (UI badge)
    side_effect: false
    phase: 1                               # phase in which it must be implemented
    input_schema: {...JSON Schema...}
    output_schema: {...JSON Schema...}
    # side-effect tools only:
    monetary_fact: null                    # fact name holding a cents amount counted toward spend caps
    facts: []                              # fact names the policy can reference
    always_requires_approval: false        # platform floor rule
    approval_title: null                   # template with {args.x} / {facts.y} / {facts.y_usd}
    consequence: null
```

`{facts.amount_cents_usd}`-style placeholders format cents as `$12.34`. A rendered `approval_title` is at most 120 characters.

### 6.2 Tools (complete list)

Common object shapes:
- `Ticket`: `{id, subject, body, requester_email, requester_name, customer_id?, status: open|pending|solved|escalated, priority: low|normal|high|urgent, tags: [str], created_at, updated_at}`
- `Comment`: `{id, author: customer|agent, body, created_at}`
- `Customer`: `{id, email, name, address: {country, state?, postal_code?}?, created_at}`
- `Charge`: `{id, customer_id, amount_cents, currency: "usd", description, status: "succeeded", refunded_cents, created_at}`
- `Product`: `{id, name, market_key, active, default_price: {id, unit_amount_cents, recurring_interval: month|year|null}}`

| Tool | Phase | Side effect / risk | Args (all required unless `?`) | Result | Facts (side-effect tools) |
|---|---|---|---|---|---|
| `helpdesk.list_tickets` | 1 | no / low | `status: open\|pending\|solved\|escalated\|all = open`, `limit: 1–100 = 20` | `{tickets: [Ticket]}` (oldest first) | — |
| `helpdesk.get_ticket` | 1 | no / low | `ticket_id` | `{ticket: Ticket, comments: [Comment]}` | — |
| `helpdesk.reply_ticket` | 1 | yes / medium | `ticket_id`, `body: 1–5000 chars`, `new_status: pending\|solved` | `{comment_id, status}` | `{}`; approval_title `Reply to ticket {args.ticket_id}`; consequence "The customer will receive this reply by email." |
| `helpdesk.escalate_ticket` | 1 | yes / low | `ticket_id`, `note: 1–2000 chars` | `{status: "escalated"}` | `{}`; approval_title `Escalate ticket {args.ticket_id}` |
| `stripe.find_customer` | 2 | no / low | `email` | `{customer: Customer?}` | — |
| `stripe.get_customer` | 2 | no / low | `customer_id` | `{customer: Customer}` | — |
| `stripe.list_charges` | 2 | no / low | `customer_id`, `limit: 1–50 = 10` | `{charges: [Charge]}` (newest first) | — |
| `stripe.create_refund` | 2 | yes / high | `charge_id`, `amount_cents: int ≥ 1`, `reason: requested_by_customer\|duplicate\|fraudulent` | `{refund_id, status: "succeeded", amount_cents}` | `amount_cents` (monetary_fact); approval_title `Refund {facts.amount_cents_usd} on charge {args.charge_id}`; consequence "Money will be returned to the customer's card. This cannot be undone." |
| `stripe.list_products` | 2 | no / low | `limit: 1–50 = 20` | `{products: [Product]}` | — |
| `stripe.sales_summary` | 3 | no / low | `product_id`, `days: 1–90 = 30` | `{product_id, days, units_sold, revenue_cents, daily: [{date, units, revenue_cents}]}` | — |
| `stripe.update_product_price` | 3 | yes / high | `product_id`, `new_unit_amount_cents: int ≥ 50` | `{product_id, old_price_id, new_price_id, old_unit_amount_cents, new_unit_amount_cents}` | `old_unit_amount_cents`, `new_unit_amount_cents`, `change_pct` (signed float), `abs_change_pct`; approval_title `Change price of {args.product_id} to {facts.new_unit_amount_cents_usd} ({facts.change_pct}%)`; consequence "New customers will be charged the new price." |
| `stripe.list_pending_invoice_items` | 3 | no / low | `customer_id?`, `limit: 1–100 = 100` | `{items: [{id, customer_id, description, amount_cents, created_at}]}` | — |
| `stripe.create_draft_invoice` | 3 | yes / medium | `customer_id`, `tax_rate_bps: 0–3000`, `memo?: ≤500 chars` | `{invoice_id, status: "draft", subtotal_cents, tax_cents, total_cents, item_ids: [str]}` | `total_cents` (not monetary for spend cap: `monetary_fact: null`); approval_title `Create draft invoice for {args.customer_id}` |
| `stripe.finalize_invoice` | 3 | yes / high | `invoice_id` | `{invoice_id, status: "open", total_cents, hosted_invoice_url?}` | `total_cents`; **always_requires_approval: true**; approval_title `Finalize and send invoice {args.invoice_id} ({facts.total_cents_usd})`; consequence "The invoice will be sent to the customer and become payable." |
| `market.competitor_prices` | 3 | no / low | `market_key` | `{market_key, observations: [{competitor, unit_amount_cents, observed_at}]}` | — |
| `market.review_sentiment` | 3 | no / low | `market_key`, `days: 1–90 = 30` | `{market_key, score: -1..1, sample_size, highlights: [str] (≤5)}` | — |
| `tax.lookup_rate` | 3 | no / low | `country: ISO-3166 alpha-2`, `region?: str`, `postal_code?: str` | `{rate_bps, jurisdiction, source: "static-2026", disclaimer}` | — |
| `tax.filing_calendar` | 3 | no / low | `country`, `region?`, `as_of: date` | `{deadlines: [{jurisdiction, period, due_date, form}], disclaimer}` | — |

### 6.3 Fact computation

Facts are computed by the broker before the policy check.

| Tool | Facts |
|---|---|
| `stripe.create_refund` | `amount_cents = args.amount_cents` |
| `stripe.update_product_price` | `old_unit_amount_cents` is fetched with a read of the product (same back end). `change_pct = round((new - old) / old * 100, 2)`. `abs_change_pct = abs(change_pct)`. |
| `stripe.create_draft_invoice` | `total_cents` = the sum of the customer's pending items × (1 + bps/10000), rounded half-up. Computed with a read call. |
| `stripe.finalize_invoice` | `total_cents` from reading the invoice. In live mode, read the Stripe invoice. In sandbox mode, use the demo-saas read tool `stripe._get_invoice`, which is internal: not in the catalog and not callable by agents. |

### 6.4 Live Stripe implementations (P2–P3)

These use the `stripe` Python library with `api_key=<decrypted>`, plus `idempotency_key` for writes.

| Tool | Stripe calls |
|---|---|
| `find_customer` | `Customer.list(email=..., limit=1)` |
| `get_customer` | `Customer.retrieve` |
| `list_charges` | `Charge.list(customer=..., limit=...)`, mapping `amount`→`amount_cents` and `amount_refunded`→`refunded_cents` |
| `create_refund` | `Refund.create(charge=..., amount=..., reason=...)` |
| `list_products` | `Product.list(active=True, expand=["data.default_price"])`. `market_key = product.metadata.get("market_key", product.id)` |
| `sales_summary` | `Invoice.list(status="paid", created={"gte": now - days})`, paginated up to 10 pages. Sum line items whose `price.product == product_id`. |
| `update_product_price` | `Price.create(product=..., unit_amount=new, currency="usd", recurring=<copy of old>)`, then `Product.modify(default_price=new_price)`, then `Price.modify(old, active=False)` |
| `list_pending_invoice_items` | `InvoiceItem.list(pending=True, customer=...)` |
| `create_draft_invoice` | Find or create a `TaxRate` with `metadata.am_bps == str(bps)` (`percentage=bps/100`, `inclusive=False`, `display_name="Sales tax"`). Then `Invoice.create(customer=..., pending_invoice_items_behavior="include", default_tax_rates=[tr], description=memo, auto_advance=False)`. |
| `finalize_invoice` | `Invoice.finalize_invoice(id)`, then `Invoice.send_invoice(id)` only when `collection_method=send_invoice`. Default collection is `charge_automatically`; do not send. |

## 7. Policy (P2)

The model lives in `am_contracts/policy.py` and the JSON Schema in `contracts/schemas/policy.schema.json`, both owned by VK. **Evaluation** runs in the control API (VK). **Enforcement** runs in the broker (SP).

### 7.1 Model

```json
{
  "timezone": "UTC",
  "spend_cap_cents_per_day": null,
  "max_side_effects_per_day": null,
  "working_hours": null,
  "approval_rules": [],
  "blocked_tools": []
}
```

| Field | Type | Rules |
|---|---|---|
| `timezone` | IANA string | Default `"UTC"` |
| `spend_cap_cents_per_day` | int ≥ 0 or null | null = no cap |
| `max_side_effects_per_day` | int ≥ 0 or null | |
| `working_hours` | null or `{days: [1..7] (ISO weekday, Mon=1), start: "HH:MM", end: "HH:MM"}` | `start < end`; local time in `timezone` |
| `approval_rules` | list (≤ 20) of `{tool: str, always: true}` or `{tool: str, fact: str, op: gt\|gte\|lt\|lte\|eq, value: number}` | `tool` must be a side-effect tool in the catalog; `fact` must be in that tool's `facts` |
| `blocked_tools` | list of tool names | side-effect tools only |

An empty object `{}` stored in P1 rows is treated as all defaults.

### 7.1a Shared implementation: `am_policy` (VK)

The algorithm in §7.3 is implemented **once**, as a pure function in `packages/am_policy`. Both the control API and the test kit's FakeBroker call it, so local tests and production can never disagree.

```python
from am_policy import evaluate, PolicyStats, Decision

@dataclass(frozen=True)
class PolicyStats:          # computed by the caller for "today" in policy.timezone
    side_effects_today: int         # tool_calls side_effect, status in (ok, reserved)
    spent_cents_today: int          # sum(amount_cents), status in (ok, reserved)

def evaluate(policy: Policy, tool: ToolDescriptor, facts: dict, stats: PolicyStats,
             now: datetime, *, approved: bool = False) -> Decision: ...
# Decision: decision ("allow"|"deny"|"require_approval"), reason_code, rule_index, rule_text
# approved=True skips steps 5–6 (used for the approved re-call)
def rule_texts(policy: Policy, catalog: ToolCatalog) -> list[str]: ...   # §7.2
```

### 7.2 Human-readable rule text

The control API produces this text (for `effective_rules` and `rule_text`):
- `"Ask me before stripe.create_refund when amount is greater than $50.00"`. A fact name ending in `_cents` is formatted as dollars; a fact containing `pct` gets a `%` suffix.
- `"Always ask me before stripe.finalize_invoice"`.
- Platform floor rules carry the suffix `" (platform rule)"`.

### 7.3 Evaluation algorithm

Implemented by the control API in `POST /internal/v1/policy/evaluate`. The first matching step wins.

1. If `tool ∈ blocked_tools` → `deny TOOL_BLOCKED`.
2. If `side_effect` and `working_hours` is set and the current local time is outside it → `deny OUTSIDE_WORKING_HOURS`.
3. If `side_effect` and `max_side_effects_per_day` is set and the count of today's `tool_calls` (installation, `side_effect`, `status in (ok, reserved, in_doubt)`, local calendar day in `timezone`) is ≥ the limit → `deny DAILY_ACTION_LIMIT`.
4. If the tool has a `monetary_fact` and `spend_cap_cents_per_day` is set and `sum(today's amount_cents, status in (ok, reserved, in_doubt)) + facts[monetary_fact]` > the cap → `deny SPEND_CAP_EXCEEDED`.
5. If the catalog marks the tool `always_requires_approval` → `require_approval` (rule_index `-1`, platform rule).
6. For each approval rule in order: when `rule.tool == tool` and (`always`, or `op(facts[fact], value)`) → `require_approval` with that `rule_index`.
7. Otherwise → `allow`.

The approved re-call (after the buyer approves) is evaluated again. If it is denied in steps 1–4 at that point (for example, the cap was reached meanwhile), the deny wins.

## 8. Broker module layout (suggested; internal to SP)

```
am_broker/
  app.py            routers: sdk_lifecycle, sdk_llm, sdk_tools, sdk_human, sdk_actions, sdk_knowledge, sdk_agents, internal
  tokens.py         mint/verify JWT
  auth.py           FastAPI dependency: RunPrincipal(run_id, attempt, tenant_id, installation_id, caps, ...)
  control_client.py typed client for control /internal/v1 (am_contracts models)
  status_cache.py   TTL cache (run status, backends)
  tools/
    catalog.py      load + validate args
    facts.py
    executor.py     algorithm §3.3
    approvals.py    §4
    backends/sandbox.py  live_stripe.py  local_tax.py
  crypto.py         AES-GCM (P2)
  mcp.py            build_mcp_app(BrokerToolInvoker(...)) → exact route /mcp + lifespan hook (P3; §10.2, §10.6)
```

## 9. Tests SP must provide

1. Token tests: tampered, expired, wrong audience → 401. A superseded attempt → 409.
2. Capability matrix: for every `/sdk/v1` endpoint, a missing capability → 403 and nothing is forwarded (assert no control or back-end call with `respx`).
3. Tool algorithm: validation, idempotency-key requirement, back-end routing per mode, error mapping, reporting payloads.
4. Approval protocol: every by-key state (404, open, approve, reject, expired, cancelled). Same args + same idempotency key → same key; changed args or a new idempotency key → new key.
8. Spend-cap race: 20 concurrent refund calls against a cap that allows 3 → exactly 3 execute (the reservation is created under the advisory lock; control-api is real in this integration test).
5. Crypto: round trip; a wrong AAD fails; key rotation (decrypt v1 while v2 is active).
6. Live Stripe with `respx`, or with Stripe's `stripe-mock` container in CI: each tool's mapping.
7. Pause/cancel: after the status cache expires (≤ 2 s), tool calls fail with `RUN_CANCELLED`.

## 10. MCP facade (P3)

The broker serves the platform tools over the **Model Context Protocol**, so agents built with any MCP-capable framework or client library can use marketplace tools. It is a second front end on the **same executor** (§3.3): capability checks, argument validation, policy, approvals, back-end routing, idempotency and reporting are identical. Nothing in this section bypasses or duplicates that logic.

### 10.1 Scope

- **Tools only.** The facade advertises the `tools` capability (`listChanged: false`). It does not offer resources, prompts, sampling or elicitation.
- Agents still use the `agentmkt` SDK for the run lifecycle (handshake, heartbeat, events, result) and for LLM, human and actions calls. MCP replaces only `ctx.tools`, and only if the agent chooses to.
- `/mcp` is reachable only from agent workloads (same network rules as `/sdk/v1`). It is not exposed through the proxy or ingress.

### 10.2 Transport and authentication

- **Transport:** MCP **Streamable HTTP**, endpoint `POST /mcp` on the broker (`http://broker:8100/mcp` in dev; the FQDN on staging). It runs in **stateless mode** (no `Mcp-Session-Id`; each request is independent) and uses **JSON responses** (no SSE streaming). `GET /mcp` returns `405`.
- **Implementation (mcp 2.3.0, verified):**
  - Use the low-level `mcp.server.lowlevel.Server(name, version, instructions=..., on_list_tools=..., on_call_tool=...)` wrapped by `mcp.server.streamable_http_manager.StreamableHTTPSessionManager(app=server, stateless=True, json_response=True, security_settings=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=["broker:8100", "broker.am-platform.svc.cluster.local:8100", "127.0.0.1:*", "localhost:*"], allowed_origins=[]))`.
  - **Lifespan:** the broker's FastAPI lifespan must enter `session_manager.run()`; otherwise every request fails with "task group is not initialized".
  - **Routing:** register an exact route `/mcp` (methods POST/GET/DELETE) whose ASGI endpoint calls `session_manager.handle_request(scope, receive, send)`. Do **not** use a `Mount("/mcp")`, which produces `/mcp/` redirects.
  - **Authentication** happens in that endpoint before delegating. The resolved principal is stored in a `contextvars.ContextVar` that the `on_list_tools`/`on_call_tool` handlers read.
  - `FastMCP` does not exist in mcp 2.x (it became `MCPServer`), and it is not used.
- **Protocol version:** negotiated per the MCP spec. The server supports whatever versions the pinned `mcp` SDK supports.
- **Server info:** `{name: "agentmkt-broker", version: <broker version>}`. `instructions`: `"Marketplace tools for one agent run. Side-effect tools require idempotency_key. If a call returns APPROVAL_PENDING, retry the identical call later."`
- **Auth:** `Authorization: Bearer <run token>`, verified with exactly the same dependency as `/sdk/v1` (§2). This includes the run-status gate. Failure → HTTP `401` (no JSON-RPC body); a cancelled run → see §10.4.
- **Feature flag:** `AM_MCP_ENABLED` (P3 default `true`).

### 10.3 `tools/list`

There is one MCP tool for each `tool:*` capability in the token, ordered by name.

| MCP field | Value |
|---|---|
| `name` | `<connector>__<tool>`, e.g. `stripe__create_refund` (double underscore; connector names never contain `_`, so the mapping back splits on the first `__`) |
| `title` | catalog `title` |
| `description` | catalog `description`; for side-effect tools, append `"\n\nChanges data. Requires a stable idempotency_key derived from what you are changing (e.g. the ticket id)."` |
| `inputSchema` | catalog `input_schema`. For side-effect tools, add property `idempotency_key: {type: string, pattern: "^[A-Za-z0-9_.:\\-]{1,128}$", description: "Stable key; retries with the same key never repeat the effect."}` and add it to `required`. The catalog must never define an argument named `idempotency_key` (catalog test) |
| `outputSchema` | catalog `output_schema` |
| `annotations` | `{title, readOnlyHint: not side_effect, destructiveHint: risk == "high", idempotentHint: true, openWorldHint: connector.live_backend}` |

### 10.4 `tools/call`

1. Map `name` to the catalog tool. An unknown name, or a tool not in the token's capabilities → JSON-RPC error `-32602` (invalid params) with message `"Unknown tool: <name>"`. Hidden tools are reported as unknown so they aren't revealed.
2. Remove `idempotency_key` from `arguments` and call the shared executor with `(tool, args, idempotency_key)`.
3. **Success** → `CallToolResult{content: [{type: "text", text: <canonical JSON of result>}], structuredContent: result, isError: false}`.
4. **Approval:** if the executor returns `APPROVAL_PENDING`, the facade waits on that input request (control long poll, total ≤ `AM_MCP_APPROVAL_WAIT_S` = 20 s).
   - Approved within the wait → re-execute the identical call and return its result.
   - Rejected → the error result `ACTION_REJECTED`.
   - Still open → the error result `APPROVAL_PENDING` with `details.input_request_id`, and text `"APPROVAL_PENDING: the owner must approve this action. Call this tool again with the same arguments later."` The approval key is deterministic (§4), so the identical retry succeeds once approved.
5. **Tool-level errors** → `CallToolResult{isError: true, content: [{type: "text", text: "<CODE>: <message>\n<canonical JSON of {code, message, details}>"}]}` with **no `structuredContent`**, because it would have to match the tool's `outputSchema`. Used for `CAPABILITY_DENIED`, `POLICY_DENIED`, `ACTION_REJECTED`, `APPROVAL_PENDING`, `APPROVAL_EXPIRED`, `TOOL_ERROR`, `NEEDS_CONNECTION`, `VALIDATION_ERROR`, `IDEMPOTENCY_KEY_REQUIRED`, `UPSTREAM_ERROR`. These are tool errors in the MCP sense, so the model or agent can see and react to them.
6. **Run-level errors** → a JSON-RPC error. `RUN_CANCELLED` and `ATTEMPT_SUPERSEDED` → `-32000` with `data: {code}`. An unexpected failure → `-32603`.

Every call is reported to the control API exactly as in §3.3. The tool-call record gains no new fields: MCP calls are indistinguishable from SDK calls in the audit log, by design.

### 10.5 SDK support (NG)

`RunContext.mcp: McpEndpoint` with the attribute `url = PLATFORM_BROKER_URL + "/mcp"` and the method `headers() -> {"Authorization": "Bearer <current run token>"}`. It's a method because the token is refreshed through heartbeats (§2); open a new session at least every 60 minutes. Usage with the official client (mcp 2.3.0):

```python
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from mcp.client.streamable_http import create_mcp_http_client  # also needed

async with streamable_http_client(
    ctx.mcp.url, http_client=create_mcp_http_client(headers=ctx.mcp.headers())
) as (read, write, *_):
    async with ClientSession(read, write) as session:
        await session.initialize()
        tools = await session.list_tools()
        res = await session.call_tool("helpdesk__list_tickets", {"status": "open", "limit": 5})
```

`agentmkt.mcp.call_with_approval(session, name, arguments, *, max_wait_s=86400, poll_s=15)` is a helper that repeats a call while the result is `APPROVAL_PENDING` (heartbeats continue). It raises the same SDK exceptions as `ctx.tools.call` for the other error codes.

### 10.6 `am_mcp_facade` package (SP; contract I-19)

```python
from am_mcp_facade import build_mcp_app, ToolInvoker, FacadeToolError, Principal

class ToolInvoker(Protocol):
    async def list_tools(self, principal: Principal) -> list[ToolDescriptor]          # only tools in caps
    async def call_tool(self, principal: Principal, tool: str, args: dict,
                        idempotency_key: str | None) -> dict                          # raises FacadeToolError
    async def wait_input_request(self, principal: Principal, input_request_id: str,
                                 wait_s: int) -> dict                                 # {"state", "answer"}

class FacadeToolError(Exception):
    code: str; message: str; details: dict; run_level: bool   # run_level → JSON-RPC error instead of isError result

@dataclass(frozen=True)
class McpFacade:
    endpoint: ASGIApp                                   # register as the exact route /mcp (POST, GET, DELETE)
    lifespan: Callable[[], AbstractAsyncContextManager[None]]   # = session_manager.run; enter it in the host app's lifespan

def build_mcp_app(invoker: ToolInvoker, *, authenticate: Callable[[Request], Awaitable[Principal]],
                  approval_wait_s: int = 20, server_version: str) -> McpFacade
```

The broker registers `facade.endpoint` at `/mcp` and enters `facade.lifespan()` inside its FastAPI lifespan with a `BrokerToolInvoker` wrapping its executor. NG's `FakeBroker` does the same with an invoker over the in-memory workspace, so `agentmkt test` supports MCP agents with no extra code.

### 10.7 Tests

- **SP:** facade unit tests for the name mapping, the schema augmentation, every error mapping, and the approval wait (approve, reject, timeout); a catalog test that no tool defines `idempotency_key`.
- **NG:** conformance-suite MCP cases using the official `mcp` client against both the real broker and FakeBroker:
  - `initialize`;
  - `tools/list` equals the capabilities;
  - a read call;
  - a side-effect call without a key → `IDEMPOTENCY_KEY_REQUIRED`;
  - `APPROVAL_PENDING` → approve → the identical retry succeeds and executes once;
  - a hidden tool → `-32602`;
  - a cancelled run → `-32000`;
  - a bad token → HTTP 401.
- **Manual:** the MCP Inspector, connected to a dev broker with a token minted via `POST /internal/v1/run-tokens`, lists and calls tools.
