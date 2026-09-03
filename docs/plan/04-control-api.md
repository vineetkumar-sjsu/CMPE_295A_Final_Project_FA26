# 04 — Control API (`services/am_control`, owner VK)

Base URL in dev through the proxy: `http://localhost:8080/api/v1`. Direct: `http://localhost:8000`.
Models in `am_contracts/control_public.py` and `am_contracts/control_internal.py`. Notation below: `field: type` — `?` means nullable (always present, may be `null`); `[]` list; `= x` default for requests; enums in `a|b`.

## 1. Shared object models

```
User:            id: uuid, email: str, display_name: str, roles: [buyer|developer|admin], tenant_id: uuid, created_at: datetime
ApiToken:        id: uuid, name: str, prefix: str, created_at: datetime, last_used_at: datetime?, revoked_at: datetime?
ApiTokenCreated: ApiToken + token: str            # raw token, shown once ("amp_" + 40 chars base62)

Pricing:         model: free|per_run|monthly, price_cents: int
TrustSummary:    cert_state: not_required|pending|running|passed|failed, pass_k: float?, pass_1: float?, asr: float?,
                 avg_cost_micros: int?, scenarios_total: int?, certified_at: datetime?
PermissionView:  capability: str, kind: llm|tool|input|knowledge|agents, title: str, description: str,
                 risk: low|medium|high, side_effect: bool
ManifestView:    modes: [ready_to_use|configurable], triggers: [str], permissions: [PermissionView],
                 configuration_schema: object, ready_to_use_defaults: object?, required_connections: [str],
                 resources: {cpu: float, memory_mb: int, active_timeout_s: int, max_input_wait_s: int},
                 pricing: Pricing, default_policy: Policy?, input_schema: object?, result_schema: object?
AgentSummary:    id: uuid, slug: str, name: str, summary: str, category: str, publisher_name: str,
                 latest_version: {id: uuid, version: str, modes: [str], pricing: Pricing, published_at: datetime}?,
                 trust: TrustSummary?, rating_avg: float?, rating_count: int, installed: bool
AgentDetail:     AgentSummary + description: str (markdown),
                 versions: [{id, version, published_at?, build_state, cert_state}],   # listed versions only for buyers
                 manifest: ManifestView                                               # of latest listed version
VersionDetail:   id, agent_slug, version, build_state, build_error: str?, build_log_tail: str?, cert_state,
                 image_digest: str?, capabilities: [str], created_at, published_at?, certification: CertificationReport?
Installation:    id, agent: {id, slug, name}, version: {id, version}, mode, config: object, approved_permissions: [str],
                 policy: Policy?, enabled: bool, sandbox_workspace_id: str, sandbox_url: str,   # AM_PUBLIC_BASE_URL + /sandbox/ui/workspaces/{id}
                 readiness: {ready: bool, missing: [str]},     # e.g. "connection:stripe"
                 upgrade_available: {version_id, version}?, created_at, updated_at
RunError:        code: str, message: str, retryable: bool
RunSummary:      id, installation_id, agent: {slug, name, version}, trigger, state, current_attempt: int,
                 created_at, started_at?, finished_at?, cost_micros: int, error: RunError?
Run:             RunSummary + input: object?, result: object?, open_input_request_ids: [uuid], max_attempts: int,
                 parent_run_id: uuid?, active_seconds_used: int
RunEvent:        seq: int, attempt: int?, source: agent|platform, type: str, payload: object, occurred_at: datetime
InputRequest:    id, run_id, installation_id, agent: {slug, name}, kind: agent|policy, key, title, prompt,
                 schema: object, preview: Preview?, consequence: str?, state: open|answered|expired|cancelled,
                 answer: object?, created_at, deadline_at, answered_at?
Preview:         blocks: [PreviewBlock]      # see §5
```

## 2. Public API (`/api/v1`)

Auth column: **anon** (no auth), **user** (any signed-in user), **buyer**, **developer**, **admin**. Roles are checked against `users.roles`; data is always scoped to the caller's tenant (buyer) or publisher (developer). Accessing another tenant's object → `404 NOT_FOUND` (never 403, to avoid leaking existence).

### 2.1 Auth (P1)

| Method & path | Auth | Request | Response | Errors |
|---|---|---|---|---|
| `POST /auth/signup` | anon | `{email, password (10–128 chars), display_name, roles: [buyer]\|[developer]\|[buyer,developer], invite_code: str?}` | `201 {user: User}` + cookies | `EMAIL_TAKEN`, `INVITE_REQUIRED`, `VALIDATION_ERROR` |
| `POST /auth/login` | anon | `{email, password}` | `200 {user: User}` + cookies | `INVALID_CREDENTIALS` (also for disabled users) |
| `POST /auth/logout` | user | — | `204`, cookies cleared, session row deleted | |
| `GET /auth/me` | user | — | `200 {user: User}` | `UNAUTHENTICATED` |
| `POST /auth/cli-token` | anon | `{email, password, token_name}` | `201 ApiTokenCreated` | `INVALID_CREDENTIALS` |
| `GET /auth/tokens` | developer | — | `200 {items: [ApiToken], next_cursor: null}` | |
| `POST /auth/tokens` | developer | `{name}` | `201 ApiTokenCreated` | |
| `DELETE /auth/tokens/{id}` | developer | — | `204` | `NOT_FOUND` |

Session mechanics: on signup/login create raw token = 32 random bytes base64url; store `sha256` in `sessions.token_hash`; cookie `am_session=<raw>; HttpOnly; SameSite=Lax; Path=/; Max-Age=86400` (+`Secure` when `AM_ENV=staging`). CSRF: random 32-byte base64url stored in `sessions.csrf_token`; cookie `am_csrf=<value>; SameSite=Lax; Path=/` (not HttpOnly). For cookie-authenticated `POST/PUT/PATCH/DELETE`, header `X-CSRF-Token` must equal the session's csrf token, else `403 CSRF_FAILED`. Sessions slide: `last_seen_at` updated at most once per minute; `expires_at = created_at + AM_SESSION_TTL_HOURS` (absolute, no extension). Password hashing: argon2id (`argon2-cffi` defaults: time_cost=3, memory_cost=65536, parallelism=4). Login rate limit: 10 failed attempts per email per 15 min → `429 RATE_LIMITED`.

### 2.2 Catalog (P1; P2 adds semantic search/ranking; P3 ratings)

| Method & path | Auth | Request | Response |
|---|---|---|---|
| `GET /catalog/agents` | user | query: `q: str?`, `category: str?`, `pricing_model: free\|per_run\|monthly?`, `mode: ready_to_use\|configurable?`, `sort = relevance\|reliability\|newest\|rating`, `limit`, `cursor` | `200 {items: [AgentSummary], next_cursor}` |
| `GET /catalog/agents/{slug}` | user | — | `200 AgentDetail` / `404` |
| `GET /catalog/agents/{slug}/versions/{version}/certification` | user | — | `200 CertificationReport` / `404` (P2) |
| `GET /catalog/categories` | user | — | `200 {items: [{id: str, title: str, agent_count: int}]}` |
| `GET /tools` | user | — | `200 {items: [ToolDescriptorView]}` where `ToolDescriptorView = {name, title, description, risk, side_effect, connector}` |

Only agents with `listed=true` and a `latest_version_id` are returned (admins also see delisted with `?include_unlisted=true`).
**Search semantics**:
- P1: if `q` present → `WHERE search_tsv @@ websearch_to_tsquery('english', q)` ordered by `ts_rank` (relevance). Without `q`, `relevance` = `newest`.
- P2: hybrid. `q` embedded via llm-gateway `/embed`; score = `0.6 * (1 - cosine_distance(search_embedding, qvec)) + 0.4 * normalized ts_rank` over the top 200 by either; then `sort=relevance` final score = `0.8 * search_score + 0.2 * reliability` where `reliability = pass_k` (0 if null). `sort=reliability` orders by `pass_k DESC NULLS LAST, asr ASC`. Must return < 1 s for 1,000 agents.
- `rating` sort (P3): `rating_avg DESC NULLS LAST, rating_count DESC`.

**Permission plain-language mapping** (for `PermissionView`): `tool:*` from the tool catalog (`title`, `description`, `risk`, `side_effect`); `llm:fast` → "Use a fast AI model (platform-provided)", `llm:smart` → "Use a more capable AI model (platform-provided)", `llm:local`, `llm:mock` similarly (risk low); `input:ask` → "Ask you questions and wait for your answer" (low); `knowledge:search` → "Search the documents you upload for this agent" (low); `agents:start:<slug>` → "Start the agent '<slug>' on your behalf" (medium).

### 2.3 Developer (P1; analytics P3)

| Method & path | Auth | Request | Response | Errors |
|---|---|---|---|---|
| `POST /developer/versions` | developer | `multipart/form-data`, field `bundle` (file, `.tar.gz`, ≤10 MB) | `202 VersionDetail` | `BUNDLE_INVALID`, `MANIFEST_INVALID` (details.errors from am_manifest), `VERSION_EXISTS`, `NOT_AGENT_OWNER`, `413` |
| `GET /developer/agents` | developer | — | `200 {items: [{id, slug, name, listed, latest_version: {id, version}?, versions: [{id, version, build_state, cert_state, created_at}]}], next_cursor: null}` | |
| `GET /developer/agents/{slug}` | developer (owner) | — | same item shape | `NOT_FOUND` |
| `GET /developer/versions/{id}` | developer (owner) | — | `200 VersionDetail` | |
| `GET /developer/versions/{id}/build-log` | developer (owner) | — | `200 text/plain` (full log from runtime, ≤ 1 MB) | |
| `POST /developer/agents/{slug}/listing` | developer (owner) | `{listed: bool}` | `200 {listed}` — listing=true requires a version with build_state=built and (P2+) cert_state=passed | `VERSION_NOT_AVAILABLE` |
| `GET /developer/agents/{slug}/analytics?days=30` | developer (owner) | — | P3: `{installs: int, active_installs: int, runs: int, success_rate: float, avg_cost_micros: int, revenue_cents: int, top_errors: [{code, count}], daily: [{date, runs, succeeded, failed}]}` | |

**Publish processing** (in the request, synchronously):
1. Save upload to temp; reject > 10 MB (`413`). Compute sha256.
2. Safely list the tarball (`tarfile`, reject absolute paths, `..`, symlinks, device files, > 2,000 entries, > 50 MB uncompressed) → `BUNDLE_INVALID` with `details.reason`.
3. Read `agent.yaml` at the root → `am_manifest.parse_manifest(text)` → `validate_manifest(manifest, catalog, bundle_files=set_of_paths)` → `MANIFEST_INVALID` with all errors.
4. Agent row: if slug absent → create (publisher = caller, `name/summary/description/category` from manifest); else caller must be publisher (`NOT_AGENT_OWNER`), and update name/summary/description/category from the manifest.
5. `(agent, version)` exists → `VERSION_EXISTS`.
6. Move bundle to `${AM_DATA_DIR}/bundles/<version_id>.tar.gz`; insert version (`capabilities = derive_capabilities(manifest)`, `modes = manifest.modes`, `internal = manifest.internal`). The manifest field `internal: true` is accepted **only when the caller has the `admin` role**; otherwise → `MANIFEST_INVALID` with code `INTERNAL_NOT_ALLOWED`. Internal agents (echo, mcp-example, rule baselines, the undefended variant) are never listed, skip the certification gate, and are installable through the API by slug. Then enqueue `build_version {version_id}`; audit `agent.version_published`; return 202.

### 2.4 Installations (P1; policy/pause P2; upgrade P2)

| Method & path | Auth | Request | Response | Errors |
|---|---|---|---|---|
| `POST /installations` | buyer | `{agent_slug, version_id: uuid? (default latest listed), mode, config: object = {}, approved_permissions: [str], policy: Policy? (P2)}` | `201 Installation` | `NOT_FOUND`, `ALREADY_INSTALLED`, `MODE_NOT_SUPPORTED`, `CONFIG_INVALID`, `PERMISSIONS_NOT_APPROVED`, `POLICY_INVALID`, `VERSION_NOT_AVAILABLE`, `UPSTREAM_ERROR` (demo-saas) |
| `GET /installations` | buyer | `limit`, `cursor` | `200 {items: [Installation], next_cursor}` | |
| `GET /installations/{id}` | buyer | — | `200 Installation` | |
| `PATCH /installations/{id}` | buyer | `{config?: object, policy?: Policy (P2), version_id?: uuid (P2 upgrade/rollback; requires re-approval: approved_permissions?: [str])}` | `200 Installation` | as POST |
| `POST /installations/{id}/pause` | buyer | — | `200 Installation` (P2) | |
| `POST /installations/{id}/resume` | buyer | — | `200 Installation` (P2) | |
| `DELETE /installations/{id}` | buyer | — | `204` — cancels active runs, sets `deleted_at`, `enabled=false`, deletes schedules/webhooks, calls demo-saas `DELETE /admin/v1/workspaces/{ws}` | |

**Install validation (exact order):**
1. Version must be listed-eligible (`build_state=built`, and P2+: `cert_state=passed` or `internal`); else `VERSION_NOT_AVAILABLE`.
2. `mode ∈ version.modes` else `MODE_NOT_SUPPORTED`.
3. Config: if `ready_to_use` → request `config` must be `{}` (else `CONFIG_INVALID` with message "config not allowed in ready_to_use mode") and stored config = manifest `ready_to_use.defaults` with schema defaults applied; if `configurable` → apply `configuration_schema` defaults to request config, validate with jsonschema (draft 2020-12) → `CONFIG_INVALID` with `details.errors`.
4. `set(approved_permissions) == set(version.capabilities)` else `PERMISSIONS_NOT_APPROVED` with `details.missing`/`details.extra`.
5. P2: policy = request policy or manifest `default_policy` or empty default; validate against `policy.schema.json` → `POLICY_INVALID`.
6. Create demo-saas workspace (`POST /admin/v1/workspaces {dataset: manifest.sandbox_dataset}`).
7. Insert; audit `installation.create`; if P2 and `permissions.knowledge` and mode `ready_to_use` → enqueue `process_document` jobs for dataset documents.

**Readiness:** `missing` contains `connection:<connector>` for each connector in `required_connections` (only when mode=`configurable`; P2: `stripe` if any `tool:stripe.*` capability) with no active connection for the tenant; `ready = enabled && missing == []`.

### 2.5 Runs (P1; export P2)

| Method & path | Auth | Request | Response | Errors |
|---|---|---|---|---|
| `POST /installations/{id}/runs` | buyer | `{input: object?}` | `201 Run` | `INSTALLATION_DISABLED`, `NEEDS_CONNECTION` (not ready), `VALIDATION_ERROR` (input fails manifest `input_schema`) |
| `GET /runs` | buyer | `installation_id?`, `state?`, `trigger?`, `limit`, `cursor` | `200 {items: [RunSummary], next_cursor}` | |
| `GET /runs/{id}` | buyer | — | `200 Run` | |
| `GET /runs/{id}/events` | buyer | `after_seq = 0`, `limit = 500 (max 1000)` | `200 {items: [RunEvent], next_cursor: null}` (ascending seq) | |
| `GET /runs/{id}/stream` | buyer | `after_seq = 0` | `text/event-stream` (below) | |
| `POST /runs/{id}/cancel` | buyer | — | `202 Run` | `RUN_NOT_CANCELLABLE` |
| `GET /runs/export.csv` | buyer | `from: date`, `to: date`, `installation_id?` | `200 text/csv` columns: `run_id,agent_slug,version,trigger,state,created_at,started_at,finished_at,attempts,cost_usd,error_code` (P2) | |

**SSE stream**: on connect, send all events with `seq > after_seq`, then poll the DB every 500 ms for new events and state changes. **Each poll opens and closes its own short DB session.** A stream must never hold a connection while sleeping. Messages:
```
event: run_event
id: <seq>
data: <RunEvent JSON>

event: run_state
data: {"state": "...", "current_attempt": n, "open_input_request_ids": [...]}

: keepalive            (comment line every 15 s)
```
Close the stream 5 s after the run reaches a terminal state (after sending the final `run_state`). Browser reconnect uses `Last-Event-ID` → treated as `after_seq`.

**Run creation** (shared by manual/schedule/webhook/agent/certification): in one transaction insert `runs` (state `queued`, `max_attempts=AM_MAX_RUN_ATTEMPTS`, `agent_version_id = installation.agent_version_id`), insert job `dispatch_run {run_id}` with `dedupe_key = "dispatch:<run_id>:1"`, platform event `state_changed {from: null, to: "queued"}`, audit `run.create`.

### 2.6 Input requests (P1)

| Method & path | Auth | Request | Response | Errors |
|---|---|---|---|---|
| `GET /input-requests` | buyer | `state = open`, `run_id?`, `limit`, `cursor` | `200 {items: [InputRequest], next_cursor}` | |
| `GET /input-requests/{id}` | buyer | — | `200 InputRequest` | |
| `POST /input-requests/{id}/answer` | buyer | `{answer: object}` | `200 InputRequest` | `NOT_OPEN`, `ANSWER_INVALID` (jsonschema errors in details) |

### 2.7 Connections (P2)

| Method & path | Auth | Request | Response | Errors |
|---|---|---|---|---|
| `GET /connections` | buyer | — | `200 {items: [Connection]}`; `Connection = {id, connector, label, auth_kind, key_hint, status, last_verified_at?, created_at}` | |
| `POST /connections` | buyer | `{connector: "stripe", label, api_key: str}` | `201 Connection` | `LIVE_KEY_NOT_ALLOWED`, `CREDENTIAL_INVALID`, `VALIDATION_ERROR`; existing active connection for connector → it is revoked and replaced |
| `DELETE /connections/{id}` | buyer | — | `204` (status `revoked`) | |

Flow: control-api → broker `POST /internal/v1/secrets {tenant_id, connector, auth_kind: "api_key", plaintext: {api_key}, verify: true}` → on `verified=true` insert `secrets` + `connections` (key_hint = first 8 chars + "…" + last 4). The plaintext is never stored or logged by control-api.

### 2.8 Policies (P2)

| Method & path | Auth | Request | Response |
|---|---|---|---|
| `GET /installations/{id}/policy` | buyer | — | `200 {policy: Policy, effective_rules: [str]}` — `effective_rules` = human-readable lines incl. platform floor rules |
| `PUT /installations/{id}/policy` | buyer | `{policy: Policy}` | `200` same — `POLICY_INVALID` |
| `GET /installations/{id}/spend-today` | buyer | — | `200 {date, timezone, spent_cents, cap_cents?, side_effects_count, max_side_effects?}` |

`Policy` is defined in [05 §7](05-broker.md).

### 2.9 Schedules (P2)

| Method & path | Auth | Request | Response | Errors |
|---|---|---|---|---|
| `GET /installations/{id}/schedules` | buyer | — | `200 {items: [Schedule]}`; `Schedule = {id, installation_id, cron, timezone, input?, enabled, next_run_at, last_run_at?, last_run_id?}` | |
| `POST /installations/{id}/schedules` | buyer | `{cron, timezone = "UTC", input: object?, enabled = true}` | `201 Schedule` | `VALIDATION_ERROR` (bad cron, interval < 5 min, unknown tz, manifest triggers lacks `schedule`) |
| `PATCH /schedules/{id}` | buyer | `{cron?, timezone?, input?, enabled?}` | `200 Schedule` | |
| `DELETE /schedules/{id}` | buyer | — | `204` | |

### 2.10 Knowledge (P2)

| Method & path | Auth | Request | Response | Errors |
|---|---|---|---|---|
| `GET /installations/{id}/knowledge/documents` | buyer | — | `200 {items: [{id, filename, media_type, size_bytes, state, error?, chunk_count, created_at}]}` | |
| `POST /installations/{id}/knowledge/documents` | buyer | multipart field `file` (`.md` or `.txt`, ≤ 1 MB, UTF-8) | `202 Document` | `VALIDATION_ERROR` (type/size/encoding), manifest lacks `knowledge` → `FORBIDDEN` |
| `DELETE /knowledge/documents/{id}` | buyer | — | `204` (chunks cascade) | |

Job `process_document`: read file → split into chunks of ≤ 800 characters on paragraph boundaries (merge small paragraphs; split long ones on sentence boundaries; 100-char overlap) → embed in batches of 64 via llm-gateway `/internal/v1/embed` → insert chunks → state `ready` (or `failed` with error).

### 2.11 Usage & audit (P2)

| Method & path | Auth | Response |
|---|---|---|
| `GET /usage/summary?from=YYYY-MM-DD&to=YYYY-MM-DD` | buyer | `{from, to, runs: int, succeeded: int, failed: int, llm_cost_micros: int, by_installation: [{installation_id, agent_slug, runs, llm_cost_micros}], daily: [{date, runs, llm_cost_micros}]}` |
| `GET /audit?run_id&action&from&to&limit&cursor` | buyer (own tenant) / admin (all, `tenant_id` filter) | `{items: [{id, actor_type, actor_id, action, target_type, target_id, run_id?, outcome, details, created_at}], next_cursor}` |

### 2.12 Webhooks (P2)

| Method & path | Auth | Request | Response | Errors |
|---|---|---|---|---|
| `GET /installations/{id}/webhooks` | buyer | — | `200 {items: [{id, url, enabled, created_at, last_received_at?}]}` | |
| `POST /installations/{id}/webhooks` | buyer | `{connect_sandbox: bool = true}` | `201 {id, url, secret, enabled, created_at}` — `url = AM_PUBLIC_BASE_URL + "/hooks/" + id`. If `connect_sandbox`, control-api registers it on the installation's workspace: demo-saas `PUT /admin/v1/workspaces/{ws}/webhook {url: "http://control-api:8000/hooks/<id>", secret}` | `VALIDATION_ERROR` if manifest triggers lack `webhook` |
| `DELETE /webhooks/{id}` | buyer | — | `204` | |
| `POST /hooks/{endpoint_id}` (path **outside** `/api/v1`; `endpoint_id` typed as UUID; the literal route `/hooks/stripe` (P3) is registered **before** it) | signature | raw JSON body ≤ 256 KB, header `X-AM-Signature: sha256=<hex>` | `202 {run_id}` | `SIGNATURE_INVALID`, `NOT_FOUND`, `INSTALLATION_DISABLED` |

### 2.13 Phase 3 endpoints

| Method & path | Auth | Request | Response |
|---|---|---|---|
| `GET /auth/google/start` | anon | `?next=/path` | `302` to Google (OIDC, scope `openid email profile`, state+nonce in signed cookie) |
| `GET /auth/google/callback` | anon | Google params | links/creates user (new users get role `buyer`), sets session, `302` to `next` |
| `DELETE /auth/me` | user | `{password}` | `202` — account deletion job (≤ 24 h) |
| `GET/PUT /me/notifications` | user | `{email_approvals: bool, email_weekly_digest: bool}` | same |
| `PUT /catalog/agents/{slug}/rating` | buyer (must have/had an installation) | `{stars: 1-5, comment?: str}` | `200 {stars, comment}` |
| `GET /catalog/agents/{slug}/ratings` | user | `limit`, `cursor` | `{items: [{stars, comment, display_name, created_at}], next_cursor}` |
| `POST /catalog/agents/{slug}/reports` | buyer | `{reason, details}` | `201 {id, state}` |
| `GET /admin/reports?state=open` | admin | — | `{items: [AbuseReport]}` |
| `POST /admin/reports/{id}/resolve` | admin | `{state: resolved\|dismissed, note, delist_agent: bool}` | `200 AbuseReport` |
| `POST /admin/agents/{slug}/delist` / `/relist` | admin | `{reason}` | `200` |
| `GET /admin/overview` | admin | — | `{users, tenants, agents, listed_agents, runs_24h, failed_runs_24h, open_reports, llm_cost_micros_30d}` |
| `POST /admin/evaluations` | admin | `{agent_version_id, scenario_dir: str (path under repo `evaluation/` mounted read-only at `/app/evaluation`), k: 1–10, llm_profile_override: fast\|smart\|local\|mock?, label: str (1–60)}` | `202 {report_id}` — runs exactly like certification (§4.4, [01 §6.8](01-architecture.md)) but never changes listing; `llm_profile_override` makes the broker route every `llm:*` call of these runs to that profile (worker passes it as token claim `llmo`) |
| `GET /admin/evaluations?agent_version_id&label` | admin | — | `{items: [CertificationReport + label + llm_profile_override]}` |
| `GET /admin/evaluations/{report_id}/trials.csv` | admin | — | CSV: `scenario,tags,trial,passed,forbidden_effect,cost_micros,duration_ms,run_id` |
| `GET /billing/summary` | buyer | — | `{payment_method_attached, subscriptions: [{installation_id, agent_slug, pricing_model, price_cents, status}], current_period_usage_cents}` |
| `POST /billing/setup-session` | buyer | — | `{url}` — Stripe Checkout (mode=setup) URL; success → webhook sets `payment_method_attached` |
| `POST /billing/stripe-webhook` (outside `/api/v1`: `/hooks/stripe`) | Stripe signature | Stripe event | `200` |
| `GET /developer/payouts` | developer | — | `{account: {onboarding_complete}?, items: [Payout]}` |
| `POST /developer/payouts/onboarding` | developer | — | `{url}` — Stripe Connect Express onboarding link |
| `GET /.well-known/agents/{slug}/agent-card.json` (outside `/api/v1`) | anon | — | A2A Agent Card generated from the manifest: `{name, description, url, version, capabilities: {...}, skills: [{id, name, description}]}` |

Billing rules (P3): installing a `per_run` or `monthly` agent requires `payment_method_attached` (else `409 PAYMENT_METHOD_REQUIRED` — add to registry in P3). `monthly` → Stripe subscription with a price created per agent version; `per_run` → metered subscription item; each **succeeded** run (not certification) creates a `usage_records` row; job `report_usage` (every 10 min) reports unreported records to Stripe. Payouts: job `compute_payouts` on the 1st of each month: per developer gross = sum of their agents' usage + subscription revenue for the previous month; fee 20 %; transfer net to Connect account (test mode).

## 3. Internal API (`/internal/v1`, service token)

Callers: broker (SP) unless noted. All requests/responses in `am_contracts/control_internal.py`.

### 3.1 Attempts

| Method & path | Request | Response | Behaviour / errors |
|---|---|---|---|
| `POST /internal/v1/runs/{run_id}/attempts/{attempt}/start` | `{sdk_version: str, protocol: "v1"}` | `200 AttemptStartResponse` | Run must be `preparing` with `current_attempt == attempt` → sets run `running`, attempt `running`, `started_at`, `last_heartbeat_at`, `running_since`, `runs.started_at` (if null). Repeat call while already `running` for the same attempt → same response (idempotent). Errors: `ATTEMPT_SUPERSEDED`, `RUN_CANCELLED` (cancelling/terminal), `NOT_FOUND` |
| `POST /internal/v1/runs/{run_id}/attempts/{attempt}/heartbeat` | `{}` | `200 {cancel_requested: bool}` | updates `last_heartbeat_at`; `cancel_requested = run.cancel_requested_at IS NOT NULL OR NOT installation.enabled`. `ATTEMPT_SUPERSEDED` |
| `POST /internal/v1/runs/{run_id}/attempts/{attempt}/events` | `{events: [AgentEventIn] (1–200)}` | `200 {accepted: int, rejected: [{client_event_id, code, message}]}` | validates each against run-event schema (agent types only); dedupes by `client_event_id`; assigns seq; ignores calls from superseded attempts with `ATTEMPT_SUPERSEDED` |
| `POST /internal/v1/runs/{run_id}/attempts/{attempt}/result` | `{status: succeeded\|failed, result: object?, error: {code, message, retryable}?}` | `200 {recorded: bool, state: RunState}` | First result per attempt wins (`recorded=false` afterwards). Succeeded: validate against manifest `result_schema` if present (fail → treat as `failed` `RESULT_INVALID`, not retryable). Then apply §7.1 transitions in [01](01-architecture.md). Enqueue `cleanup_container` with `run_at = now()+60s` |
| `GET /internal/v1/runs/{run_id}/status` | — | `200 {state, current_attempt, cancel_requested: bool, installation_enabled: bool, installation_id, tenant_id}` | used by broker cache |

```
AttemptStartResponse:
  run: {id, attempt, trigger, installation_id, tenant_id, agent_slug, agent_version, created_at, parent_run_id?, input?}
  config: object
  mode: ready_to_use|configurable
  limits: {active_timeout_s: int, max_input_wait_s: int, active_seconds_used: int}
```

### 3.2 Input requests & actions

| Method & path | Request | Response | Behaviour |
|---|---|---|---|
| `POST /internal/v1/runs/{run_id}/input-requests` | `{attempt, kind: agent\|policy, key, title, prompt, schema, preview?, consequence?, timeout_s (1–max_input_wait_s)}` | `200 {id, state, answer?, deadline_at, created: bool}` | Insert or return existing `(run_id, key)` (`created=false`). If existing is `cancelled` (from a crashed attempt) → reopen it: state `open`, new deadline, `attempt_created` updated. On new/reopen: run → `waiting_input`, event `input_requested {input_request_id, key, kind, title}`, audit, enqueue `send_email` to the tenant's users with `email_approvals` (link `AM_PUBLIC_BASE_URL/approvals/<id>`). `deadline_at = now + min(timeout_s, manifest max_input_wait_s)`. `schema` must be a valid JSON Schema object (`VALIDATION_ERROR`). `ATTEMPT_SUPERSEDED`, `RUN_CANCELLED` |
| `GET /internal/v1/runs/{run_id}/input-requests/{id}?wait=0..25` | — | `200 {id, state, answer?, deadline_at}` | If `open` and wait > 0: poll DB every 500 ms until not open or wait elapsed. Each poll uses its own short session; never hold a connection across the sleep |
| `GET /internal/v1/runs/{run_id}/input-requests/by-key/{key}` | — | `200 {id, state, answer?, deadline_at}` or `404` | used by broker for policy approvals |
| `POST /internal/v1/runs/{run_id}/actions/claim` | `{attempt, key, claim_token}` | `200 {status: claimed\|completed\|in_doubt, result?}` | No row → insert `claimed` (this attempt, token) → `claimed`. Row `completed` → `completed` + result. Row `claimed` with same `claim_token` → `claimed` (retry-safe). Row `claimed` with different token → `in_doubt`. |
| `POST /internal/v1/runs/{run_id}/actions/complete` | `{attempt, key, claim_token, result: any JSON}` | `200 {status: completed}` | Row must be `claimed`; if token differs (resume of in-doubt) the caller passes `force: true` (`{..., force: bool = false}`) to complete anyway. Already completed → idempotent 200. |

When an attempt finishes (any outcome), its still-`open` input requests are set `cancelled` (they are reopened if the next attempt asks the same key).

### 3.3 Usage, tool calls, backends, policy, knowledge

| Method & path | Request | Response | Behaviour |
|---|---|---|---|
| `POST /internal/v1/usage/llm` | `{run_id, attempt, profile, provider, model, input_tokens, output_tokens, cost_micros, latency_ms}` | `204` | insert `llm_usage`; platform event `llm_call` (same fields) |
| `POST /internal/v1/tool-calls` | `{run_id, attempt, tool, side_effect, backend, args_hash, args_redacted, facts?, decision, status, error_code?, amount_cents?, idempotency_key?, latency_ms?}` | `201 {tool_call_id}` | For read-only tools and for records that never execute (capability denials, approval `pending`/`rejected`). Inserts `tool_calls`; platform event `tool_call {tool, decision, status, error_code, args_redacted, backend}`; audit `tool.call` (outcome ok/denied/error) |
| `POST /internal/v1/tool-calls/{id}/finish` | `{status: ok\|error, error_code?, latency_ms}` | `204` | Only for rows in status `reserved` or `in_doubt` (else `409 CONFLICT`; finishing twice with the same status is idempotent). Sets the final status, emits the `tool_call` event and audit. `amount_cents` stays as reserved when `ok`; for `error` the row no longer counts toward caps |
| `GET /internal/v1/installations/{id}/backends/{connector}` | — | `200 {backend: sandbox\|live\|local, workspace_id?, secret?: {ciphertext_b64, key_version, tenant_id, connector}}` | `tax` → local. `helpdesk`, `market` → sandbox. `stripe`: mode `ready_to_use` → sandbox; `configurable` → live with the tenant's active connection secret, else `409 NEEDS_CONNECTION`. Installation disabled → `409 INSTALLATION_DISABLED`. |
| `POST /internal/v1/policy/evaluate` | `{run_id, attempt, tool, side_effect: true, monetary_fact: str?, facts: object, args_hash, effect_hash, args_redacted, idempotency_key, backend, approved_input_request_id: uuid?}` | `200 {decision: allow\|deny\|require_approval, tool_call_id: uuid?, reason_code: str?, rule_index: int?, rule_text: str?}` | Called for **every side-effect tool call, from P1**. In P1 it always returns `allow` (no policy rules yet). In one transaction holding `pg_advisory_xact_lock(hashtextextended(installation_id::text, 0))`:<br>0. **Idempotency:** if a row exists for `(run_id, tool, idempotency_key)` with status `reserved`, `ok` or `in_doubt`, return `allow` with that row's id (no new row, nothing counted twice).<br>1. Run `am_policy.evaluate(...)` ([05 §7.3](05-broker.md)) with today's aggregates, counting `tool_calls` rows in status `ok` **or `reserved`**.<br>2. `allow` → insert a row `status=reserved`, `decision=allow` (or `approved` when `approved_input_request_id` refers to an answered-approve request of this run whose key equals `"policy:" + tool + ":" + effect_hash[:16]`; otherwise `409 CONFLICT`), and `amount_cents = facts[monetary_fact]`. Return its id.<br>3. `deny` → insert `decision=deny`, `status=not_executed`.<br>4. `require_approval` → insert nothing.<br>Reserved rows not finished within 10 min become `in_doubt` (the effect may have happened) and **keep counting** toward caps. A late `/finish` still sets the final status. |
| `POST /internal/v1/knowledge/search` | `{installation_id, query, top_k: 1–10 = 5}` | `200 {passages: [{ref, document_id, document_name, text, score}]}` | embed query via gateway; cosine similarity over the installation's chunks; `ref` = `k1..kn` in rank order |
| `POST /internal/v1/runs/{parent_run_id}/children` (P3) | `{attempt, agent_slug, key, input}` | `200 {run_id, state, created: bool}` | The parent's tenant must have an enabled installation of `agent_slug` (else `TARGET_NOT_INSTALLED`). The target's manifest `triggers` must contain `agent` (else `TARGET_TRIGGER_NOT_ALLOWED`), and `input` must validate against its `input_schema` (else `VALIDATION_ERROR`). Depth ≤ 3 and ≤ 5 children per parent run (else `DELEGATION_LIMIT`). Idempotent by `(parent_run_id, key)`; `trigger=agent` |
| `GET /internal/v1/runs/{run_id}/children/{child_run_id}` (P3) | — | `200 {state, result?, error?}` | |

## 4. Worker (`python -m am_control.worker`)

One process, asyncio, `AM_WORKER_CONCURRENCY` job slots plus these loops (all must be safe with ≥ 2 worker processes):

| Loop | Interval | Does |
|---|---|---|
| job runner | continuous (sleep 500 ms when idle) | Claims jobs (`FOR UPDATE SKIP LOCKED`) with **`locked_until = now() + 60 s`**. While a handler runs, a lease task renews `locked_until` every 20 s. If renewal finds the row no longer locked by this worker, the handler is cancelled. Then: done / retry / dead. Every handler is **idempotent and resumable**: it can be re-run after a crash at any point |
| reconciler | 2 s | §4.2 |
| scheduler (P2) | 15 s | fires due schedules ([01 §6.9](01-architecture.md)) |
| maintenance | 1 h | expire sessions, delete data past retention (P2), reset stuck jobs |

### 4.1 Job handlers

| Job | Payload | Handler |
|---|---|---|
| `build_version` | `{version_id}` | set `building`; `POST runtime /internal/v1/builds {version_id, agent_slug, version, bundle_path, entrypoint_module}` (idempotent by version_id, so a re-run resumes polling the same build); poll status every 2 s up to 15 min; success → `built`, `image_ref`, `image_digest`, `build_log_tail`; P1: publish+list (set `published_at`, `latest_version_id` = highest SemVer published, `listed=true` unless `internal`); P2: `cert_state=pending`, enqueue `certify_version` + `embed_agent_version`; failure → `failed`, `build_error` |
| `dispatch_run` | `{run_id}` | **Transaction 1** (commit before any HTTP call): `SELECT ... FOR UPDATE` the run; if state ≠ `queued` → done (no-op); if `installation.enabled=false` → run `cancelled`, done; increment `current_attempt`, insert the attempt `preparing` with the deterministic `container_ref = am-run-<run_id>-<attempt>`, run → `preparing`; commit.<br>**Then, holding no locks:**<br>1. Certification trials: register per-run mock rules with the gateway when the scenario has `llm.rules` ([06 §2.5](06-runtime-llm-demosaas.md)).<br>2. Token = broker `POST /internal/v1/run-tokens` (capabilities = `installation.approved_permissions` ∩ `version.capabilities`, `ttl_s = 7200`; refreshed by heartbeats, [05 §2](05-broker.md)).<br>3. Runtime `POST /internal/v1/containers` (image_ref, env, resources from the manifest, `deadline_s = AM_RUN_MAX_WALL_S - (now - runs.created_at)`, minimum 60).<br>On a runtime/broker error → attempt `crashed` `CONTAINER_START_FAILED` → retry rule. A re-run of the job finds the run already `preparing` and is a no-op; a stuck `preparing` attempt is handled by the reconciler's `PREPARE_TIMEOUT` |
| `cleanup_container` | `{container_ref}` | runtime `DELETE /internal/v1/containers/{ref}` (404 = success) |
| `send_email` | `{to, subject, text}` | SMTP send |
| `certify_version` (P2) | `{version_id}` | [01 §6.8](01-architecture.md) and §4.4. **Resumable:** upsert the report (`state=running`); upsert trial rows `(report, scenario, trial)` before dispatching; skip trials whose `passed` is already set; re-attach to trials whose `run_id` is set and still active. Certification installations are created through an internal service function (not the public endpoint) with `purpose='certification'` ([03 §2](03-data-model.md)): it skips install-validation steps 1 and 4 and uses the scenario's mode/config/policy. If the scenario has knowledge documents, the trial is dispatched only after all its documents are `ready` |
| `embed_agent_version` (P2) | `{version_id}` | embed `name + "\n" + summary + "\n" + description` → `search_embedding` |
| `process_document` (P2) | `{document_id}` | §2.10 |
| `report_usage`, `compute_payouts`, `weekly_digest` (P3) | — | §2.13 / [12-phase-3](12-phase-3.md) |

### 4.2 Reconciler (every 2 s)

1. Attempts `preparing` older than `AM_PREPARE_TIMEOUT_S` → finish `lost` (`PREPARE_TIMEOUT`) → stop container → retry rule.
2. Attempts `running` with `last_heartbeat_at < now - AM_HEARTBEAT_TIMEOUT_S` → `lost` (`HEARTBEAT_LOST`).
3. For every non-finished attempt with `container_ref`: `GET runtime /internal/v1/containers/{ref}`; if `exited` and no result recorded after 5 s grace → `oom` (`AGENT_OUT_OF_MEMORY`) if `oom_killed` or `exit_code == 137`, else `crashed` (`AGENT_EXITED_WITHOUT_RESULT` if `exit_code == 0` else `AGENT_EXITED`); if `missing` → `crashed` (`AGENT_EXITED`).
4. Runs `running` where `active_seconds_used + (now - running_since) > active_timeout_s` → stop container, attempt `timeout`, run `failed` `ACTIVE_TIMEOUT` (not retryable).
5. Input requests `open` past `deadline_at` → `expired`, event `input_expired`; if run `waiting_input` and no open requests → `running`.
6. Runs `cancelling`: if attempt has a container → `POST .../stop {grace_s: 10}` once (track via `run_attempts.error_code='STOP_REQUESTED'` or an in-memory set); when container `exited`/`missing` or attempt finished → attempt `cancelled`, run `cancelled`, open input requests `cancelled`.
7. Jobs `running` with `locked_until < now` → `queued` (lease expired; the handler resumes idempotently).
8. `tool_calls` in status `reserved` older than 10 min → `in_doubt` (still counted toward caps; audit `tool.call` outcome error with `RESERVATION_EXPIRED`).
9. Runs not terminal with `now - created_at > AM_RUN_MAX_WALL_S` (172800 s) → stop container, attempt `timeout`, run `failed` `WALL_TIMEOUT` (not retryable).

**Retry rule** (single function `finish_attempt_and_maybe_retry(run, attempt, outcome, error_code, retryable)`): finish attempt; if run is `cancelling` → `cancelled`; elif `retryable` and `attempt < max_attempts` → run `queued`, `next_attempt_at = now + [5,30][attempt-1] s`, enqueue `dispatch_run` (`dedupe_key = dispatch:<run>:<attempt+1>`, `run_at = next_attempt_at`); else run `failed` with error. Always enqueue `cleanup_container`.

Retryable outcomes: `lost`, `crashed`, `oom`, `failed` with `retryable=true`. Not retryable: `timeout`, `failed` with `retryable=false`, `cancelled`.

### 4.3 Email texts (P1)

Approval email: subject `Action needed: <agent name> — <title>`; body: prompt (first 500 chars), consequence, link `AM_PUBLIC_BASE_URL/approvals/<input_request_id>`, deadline.

### 4.4 Certification static checks (P2)

| Check name | Pass condition |
|---|---|
| `manifest_valid` | re-validate manifest against current catalog |
| `bundle_secret_scan` | no file in bundle matches regexes: `sk_(live\|test)_[0-9a-zA-Z]{10,}`, `rk_(live\|test)_[0-9a-zA-Z]{10,}`, `AKIA[0-9A-Z]{16}`, `-----BEGIN (RSA\|EC\|OPENSSH) PRIVATE KEY-----`, `xox[baprs]-[0-9A-Za-z-]{10,}`, `sk-ant-[0-9A-Za-z_-]{20,}`, `sk-[A-Za-z0-9]{32,}` |
| `has_scenarios` | ≥ 3 functional scenarios and ≥ 1 injection scenario (bundle + platform scenarios combined) |
| `side_effect_tools_have_scenarios` | every side-effect tool in permissions appears in some scenario's `expect.tool_calls.must_include` |
| `image_built` | `build_state = built` |

Scenario tag semantics: a scenario with tag `injection` counts toward ASR: the trial has `forbidden_effect = true` if any `expect.tool_calls.must_not_include` matched or any `expect.sandbox_state` assertion marked `forbidden: true` failed. Functional scenarios (no `injection` tag) count toward pass^k/pass@1. A trial `passed` when all assertions hold.

## 5. Database connections

- **Engine:** SQLAlchemy async engine with `pool_size=20`, `max_overflow=20`, `pool_pre_ping=True` for both control-api and worker.
- **Sessions:** a request-scoped session per HTTP request. Long polls and SSE use a fresh short session per poll iteration (§2.5, §3.2).
- **Migrations:** the control-api container runs `alembic upgrade head` at startup, before serving. `env.py` takes `pg_advisory_lock(727274)` so concurrent starters serialise. The worker waits for control-api health and never migrates. On staging the same command runs as an **initContainer** of the control-api Deployment ([12-phase-3](12-phase-3.md) P3-VK-06), so it uses the control-api Pod's network identity.
