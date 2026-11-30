# 01 — Architecture

## 1. Services

All services run as containers in one Docker Compose project named `am`.

| Compose service | Code dir / package | Owner | Container port | Dev host port | Tech | Purpose |
|---|---|---|---|---|---|---|
| `postgres` | image `pgvector/pgvector:pg16` | VK | 5432 | 127.0.0.1:5432 | PostgreSQL 16 + pgvector | The only database (owned by `control-api`) |
| `control-api` | `services/am_control` (`python -m am_control.api`) | VK | 8000 | 127.0.0.1:8000 | FastAPI | Public REST `/api/v1`, inbound webhooks `/hooks`, internal REST `/internal/v1` |
| `worker` | `services/am_control` (`python -m am_control.worker`) | VK | — | — | asyncio process | Job queue, dispatcher, reconciler, cron, certification orchestration |
| `broker` | `services/am_broker` (`python -m am_broker`) | SP | 8100 (agent-facing), 8101 (internal) | 127.0.0.1:8100, 127.0.0.1:8101 | FastAPI | Agent-facing `/sdk/v1` + `/mcp` on 8100, platform-only `/internal/v1` on 8101; tokens, capabilities, policy enforcement, connectors, vault crypto. `container_name: am-broker` (fixed) |
| `runtime` | `services/am_runtime` (`python -m am_runtime`) | NG | 8200 | 127.0.0.1:8200 | FastAPI + docker SDK (dev) / kubernetes client + BuildKit (staging) | Builds agent images; creates/inspects/stops hardened agent workloads. In dev it is the only service with `/var/run/docker.sock` mounted; on staging it is the only service whose ServiceAccount may manage Pods in `am-agents` |
| `llm-gateway` | `services/am_llm_gateway` (`python -m am_llm_gateway`) | NG | 8300 | 127.0.0.1:8300 | FastAPI | Chat completions with structured output; embeddings; cost; budget |
| `demo-saas` | `services/am_demo_saas` (`python -m am_demo_saas`) | SP | 8400 | 127.0.0.1:8400 | FastAPI | Sandbox workspaces (helpdesk, Stripe subset, market data); read-only HTML UI |
| `web` | `apps/web` | SP | 5173 | — | Vite dev server (dev) / static build (staging) | Console, Developer Portal, Admin |
| `proxy` | `infra/caddy/Caddyfile` | VK | 80 (443 staging) | 0.0.0.0:8080 | Caddy 2 | Single entry point |
| `registry` | image `registry:3.1.2` | VK | 5000 | 127.0.0.1:5001 | Docker registry | Agent images |
| `mailpit` | image `axllent/mailpit` | VK | 1025, 8025 | 127.0.0.1:8025 | Mailpit | Dev email inbox |
| `otel-collector`, `prometheus`, `grafana` (P3) | `infra/observability/` | VK | 4317 / 9090 / 3000 | 127.0.0.1:3000 (grafana) | — | Observability |

**Proxy routes (Caddy):**

| Path | Target |
|---|---|
| `/api/*` | `control-api:8000` |
| `/hooks/*` | `control-api:8000` |
| `/.well-known/agents/*` | `control-api:8000` (Agent Cards, P3) |
| `/sandbox/ui/*` | `demo-saas:8400`, with the `/sandbox` prefix stripped. **Only the read-only UI is public**; demo-saas `/admin/v1` and `/tools/v1` are never routed |
| everything else | `web:5173` in dev; the `web` nginx Service on staging |

The browser always talks to `http://localhost:8080` (same origin).

## 2. Networks

| Network | Type | Members | Purpose |
|---|---|---|---|
| `am-platform` | bridge | every service | Service-to-service traffic |
| `am-agents` | bridge, `internal: true` (no outside route) | `broker`, plus agent containers (P1) | Agent → broker only |
| `am-run-<run_id_first12>-<attempt>` | bridge, `internal: true`, created per attempt by `runtime` (P2+) | one agent container + `am-broker` | Isolates every agent container from the other agents (replaces `am-agents` for runs in P2) |

Agent containers have **no route to the internet, the database or other services**. The broker is reachable from agents at `http://broker:8100` on `am-agents`. On per-run networks the runtime connects the broker with the alias `broker`, so the URL stays the same.

## 2.1 Staging topology (k3s, Phase 3)

Staging runs the same services as Kubernetes workloads on a **single-node k3s** cluster, deployed by the Helm chart `infra/helm/agentmkt` (owner VK). Container images are identical to the dev images.

| Compose concept (dev) | k3s equivalent (staging) |
|---|---|
| Compose service `X` | Deployment `X` + ClusterIP Service `X` in namespace **`am-platform`** (`postgres` is a StatefulSet; `worker` has no Service) |
| `proxy` (Caddy) | k3s bundled **Traefik** Ingress + cert-manager `ClusterIssuer letsencrypt` (HTTP-01); a Traefik `StripPrefix` middleware (`/sandbox`) on the `/sandbox/ui` route only |
| `web` Vite dev server | `web` Deployment: `nginx:alpine` serving the built SPA (`npm run build`), SPA fallback to `index.html` |
| volume `am-data` | PVC `am-data` (k3s `local-path`, 50 Gi), mounted by control-api, worker, runtime, llm-gateway and demo-saas. Possible because there is a single node |
| volume `am-pg` | StatefulSet volumeClaimTemplate (20 Gi) |
| volume `am-registry` | registry PVC (20 Gi) |
| `registry` | Deployment `registry:3.1.2` with PVC (20 Gi) and **`hostNetwork: true`** on port 5001. k3s `/etc/rancher/k3s/registries.yaml` mirrors `localhost:5001` → `http://127.0.0.1:5001`, so image refs stay `localhost:5001/agents/...` exactly as in dev. In-cluster pushes use `registry.am-platform.svc.cluster.local:5001` ([06 §1.4](06-runtime-llm-demosaas.md)) |
| agent containers via Docker | **Pods** in namespace **`am-agents`** (requests 50m CPU / 64 Mi, limits from the manifest; kubelet `max-pods=250`), created by `runtime` with `runtimeClassName: gvisor` (§[06 §1.4](06-runtime-llm-demosaas.md)) |
| `am-agents` internal network / per-run networks | **NetworkPolicies** in `am-agents`: default-deny ingress and egress; allow egress only to Pods labelled `app=broker` in `am-platform` on TCP 8100 and to kube-dns on 53/UDP+TCP. In `am-platform`, the broker accepts ingress from `am-agents`. Agents cannot reach each other, the internet, Postgres or any other service |
| image builds via Docker | `buildkitd` Deployment (rootful, privileged, `moby/buildkit:v0.35.1`) in its own namespace **`am-build`**, locked down by NetworkPolicies; `runtime` calls it with `buildctl` ([06 §1.4](06-runtime-llm-demosaas.md)) |
| `mailpit` | not deployed; SMTP relay (A-21) |
| `otel-collector`, `prometheus`, `grafana` | Deployments in namespace `am-observability` (chart sub-values `observability.enabled=true`) |
| `alembic upgrade head` on start | **initContainer** `migrate` in the control-api Deployment (same image; `alembic upgrade head` under an advisory lock, [04 §5](04-control-api.md)) |
| nightly backup | CronJob `am-pg-backup` (02:00 UTC): `pg_dump` → gzip → S3 (`aws s3 cp` with the node's instance-profile role), 7-day lifecycle rule on the bucket |

The agent-facing broker URL on staging is `http://broker.am-platform.svc.cluster.local:8100` (`AM_BROKER_URL_FOR_AGENTS`). Every other service URL keeps its short name (`http://control-api:8000` etc.), because those calls happen inside `am-platform`.

## 3. Component diagram

```mermaid
flowchart LR
  subgraph Clients
    B[Buyer browser]
    D[Developer: agentmkt CLI]
  end
  P[proxy :8080]
  W[web SPA]
  C[control-api]
  WK[worker]
  PG[(postgres + pgvector)]
  BR[broker]
  RT[runtime]
  LG[llm-gateway]
  DS[demo-saas]
  REG[(registry)]
  A[[agent container]]
  ST[(Stripe test API)]
  LLM[(Anthropic / OpenAI / mock)]

  B --> P --> W
  P --> C
  D --> P
  C --- PG
  WK --- PG
  WK -->|builds, containers| RT
  RT -->|docker.sock| A
  RT --> REG
  WK -->|mint run token| BR
  C -->|encrypt secrets, verify| BR
  C -->|embeddings| LG
  C -->|workspaces| DS
  A -->|/sdk/v1 only| BR
  BR -->|/internal/v1| C
  BR --> LG --> LLM
  BR -->|sandbox tools| DS
  BR -->|live tools| ST
  P -->|/sandbox| DS
```

## 4. Who calls whom (the complete interface list)

Every arrow is a contract. The provider owns it; the consumer must not depend on anything outside it.

| # | Consumer → Provider | Interface | Spec | Phase |
|---|---|---|---|---|
| I-1 | web (SP) → control-api (VK) | Public REST `/api/v1/*`, SSE | [04 §2](04-control-api.md) | P1+ |
| I-2 | CLI (NG) → control-api (VK) | Public REST: `/api/v1/auth/cli-token`, `/api/v1/developer/*` | [04 §2](04-control-api.md) | P1 |
| I-3 | agent SDK (NG) → broker (SP) | `/sdk/v1/*` | [05 §3](05-broker.md) | P1+ |
| I-4 | broker (SP) → control-api (VK) | `/internal/v1/*` (runs, attempts, events, input requests, actions, usage, tool calls, policy, backends, knowledge) | [04 §3](04-control-api.md) | P1+ |
| I-5 | worker (VK) → broker (SP) | `POST /internal/v1/run-tokens` | [05 §5](05-broker.md) | P1 |
| I-6 | control-api (VK) → broker (SP) | `POST /internal/v1/secrets` (encrypt + verify) | [05 §5](05-broker.md) | P2 |
| I-7 | worker (VK) → runtime (NG) | `/internal/v1/builds`, `/internal/v1/containers` | [06 §1](06-runtime-llm-demosaas.md) | P1 |
| I-8 | broker (SP) → llm-gateway (NG) | `POST /internal/v1/chat` | [06 §2](06-runtime-llm-demosaas.md) | P1 |
| I-9 | control-api/worker (VK) → llm-gateway (NG) | `POST /internal/v1/embed` | [06 §2](06-runtime-llm-demosaas.md) | P2 |
| I-10 | broker (SP) → demo-saas (SP) | `POST /tools/v1/{workspace_id}/{tool}` | [06 §3](06-runtime-llm-demosaas.md) | P1 |
| I-11 | control-api/worker (VK) → demo-saas (SP) | `/admin/v1/workspaces*`, `/admin/v1/datasets*` | [06 §3](06-runtime-llm-demosaas.md) | P1 |
| I-12 | testkit (NG) → `demo_saas_core` (SP) | Python API `Workspace` | [06 §3.6](06-runtime-llm-demosaas.md) | P1 |
| I-13 | control-api + CLI (VK, NG) → `am_manifest` (NG) | Python API `parse_manifest`, `validate_manifest`, `derive_capabilities` | [07 §1](07-agents-sdk-cli.md) | P1 |
| I-14 | worker (VK) → `agentmkt_testkit.assertions` (NG) | Python API `evaluate_scenario` | [07 §6](07-agents-sdk-cli.md) | P2 |
| I-15 | everyone → `am_contracts` | Pydantic wire models + tool catalog loader | [02 §3](02-conventions.md) | P1+ |
| I-16 | demo-saas (SP) → control-api (VK) | Inbound webhook `POST /hooks/{endpoint_id}` (HMAC) | [04 §2.12](04-control-api.md) | P2 |
| I-17 | control-api (VK) → Stripe (platform account) | Billing/Connect | [12-phase-3](12-phase-3.md) | P3 |
| I-18 | agent (any MCP client library) → broker (SP) | MCP over Streamable HTTP at `/mcp` (tools only) | [05 §10](05-broker.md) | P3 |
| I-19 | broker + test kit → `am_mcp_facade` (SP) | Python API `build_mcp_app(invoker)` | [05 §10.6](05-broker.md) | P3 |

## 5. Authentication between parties

| Caller | Callee | Mechanism |
|---|---|---|
| Browser | control-api | Cookie `am_session` (HttpOnly, SameSite=Lax, Secure on staging). Mutating requests must also send header `X-CSRF-Token` equal to cookie `am_csrf`. |
| CLI | control-api | `Authorization: Bearer amp_<40 chars>` (personal API token). No CSRF check for bearer auth. |
| Service | service (`/internal/v1/*`, `/admin/v1/*`, `/tools/v1/*`) | `Authorization: Bearer ${AM_INTERNAL_TOKEN}` (shared secret, ≥ 32 characters). Missing or wrong token → `401 UNAUTHENTICATED`. |
| Agent container | broker `/sdk/v1/*` and `/mcp` | `Authorization: Bearer <run token JWT>` ([05 §2](05-broker.md)) |
| demo-saas | control-api `/hooks/{id}` | Header `X-AM-Signature: sha256=<hex HMAC-SHA256(secret, raw body)>` |

Every request carries `X-Request-Id`. If it is missing, the first service generates a UUID4 and propagates it on all downstream calls and in log lines.

## 6. End-to-end flows

Each step names the exact endpoint. Unless noted, these flows apply from P1.

### 6.1 Publish (developer → listed version)

1. The CLI runs `agentmkt publish`: it validates the manifest (`am_manifest`), packages the bundle and calls `POST /api/v1/developer/versions` (multipart, field `bundle`).
2. control-api:
   1. Stores the bundle at `/data/bundles/<version_id>.tar.gz`.
   2. Parses and validates the manifest.
   3. Creates the agent (first publish) or checks ownership.
   4. Inserts the `agent_versions` row with `build_state=pending`.
   5. Enqueues job `build_version`.
   6. Returns `202`.
3. worker `build_version`: calls `POST runtime /internal/v1/builds` → polls `GET /internal/v1/builds/{build_id}` every 2 s (timeout 15 min) → on success sets `image_ref` and `image_digest`, `build_state=built`.
4. Listing:
   - **P1:** after a successful build, `published_at=now()`, `agents.latest_version_id` is updated, and `agents.listed=true`.
   - **P2:** after a successful build, `cert_state=pending` and job `certify_version` is enqueued ([§6.8](#68-certification-p2)). The agent is listed only when certification passes.
5. The CLI polls `GET /api/v1/developer/versions/{id}` every 3 s until `build_state` (P1) or `cert_state` (P2) is final.

### 6.2 Install

1. web: `GET /api/v1/catalog/agents/{slug}` → wizard → `POST /api/v1/installations {agent_slug, mode, config, approved_permissions, policy?}`.
2. control-api validates ([04 §2.5](04-control-api.md)), then calls `POST demo-saas /admin/v1/workspaces {dataset: manifest.sandbox_dataset}` → stores `sandbox_workspace_id`.
3. **P2:** if the manifest has `permissions.knowledge: true` and the mode is `ready_to_use`, control-api fetches `GET demo-saas /admin/v1/datasets/{dataset}/documents` and ingests them into the installation's knowledge base.
4. Returns the `Installation` with `readiness`.

### 6.3 Manual run (happy path)

```mermaid
sequenceDiagram
  participant Web
  participant C as control-api
  participant W as worker
  participant B as broker
  participant R as runtime
  participant A as agent
  participant G as llm-gateway
  participant S as demo-saas
  Web->>C: POST /api/v1/installations/{id}/runs
  C->>C: INSERT runs(state=queued) + jobs(dispatch_run) in one txn
  W->>C: (DB) claim dispatch_run
  W->>W: runs.state=preparing, run_attempts(n, preparing)
  W->>B: POST /internal/v1/run-tokens
  W->>R: POST /internal/v1/containers
  R->>A: docker create+start (hardened)
  A->>B: POST /sdk/v1/handshake
  B->>C: POST /internal/v1/runs/{id}/attempts/{n}/start
  C-->>B: run info + config (state=running)
  loop every 10 s
    A->>B: POST /sdk/v1/heartbeat
    B->>C: POST /internal/v1/runs/{id}/attempts/{n}/heartbeat
  end
  A->>B: POST /sdk/v1/llm/chat
  B->>G: POST /internal/v1/chat
  B->>C: POST /internal/v1/usage/llm
  A->>B: POST /sdk/v1/tools/helpdesk.list_tickets (read-only)
  B->>C: GET /internal/v1/installations/{iid}/backends/helpdesk
  B->>S: POST /tools/v1/{ws}/helpdesk.list_tickets
  B->>C: POST /internal/v1/tool-calls (record)
  A->>B: POST /sdk/v1/tools/helpdesk.reply_ticket (side effect, idempotency_key)
  B->>C: POST /internal/v1/policy/evaluate → allow + reserved tool_call_id
  B->>S: POST /tools/v1/{ws}/helpdesk.reply_ticket
  B->>C: POST /internal/v1/tool-calls/{id}/finish
  A->>B: POST /sdk/v1/events (batched)
  A->>B: POST /sdk/v1/result
  B->>C: POST /internal/v1/runs/{id}/attempts/{n}/result
  C->>C: state=succeeded; enqueue cleanup_container
  Web-->>C: GET /api/v1/runs/{id}/stream (SSE, throughout)
```

### 6.4 Agent question (`ctx.human.ask`)

1. The SDK sends `POST /sdk/v1/human/requests {key, title, prompt, schema, preview, consequence, timeout_s}`. The broker forwards it to `POST /internal/v1/runs/{id}/input-requests` with `kind=agent`.
2. control-api inserts the request (unique per run + key; returns the existing row if present), sets run `waiting_input`, emits event `input_requested`, and sends an email to the buyer.
3. The SDK long-polls `GET /sdk/v1/human/requests/{id}?wait=25` → broker → `GET /internal/v1/runs/{id}/input-requests/{rid}?wait=25`. It repeats until the state is not `open`.
4. The buyer answers: `POST /api/v1/input-requests/{rid}/answer`. control-api validates the answer against the schema, sets `answered`, sets the run back to `running` (if no other requests are open), and emits `input_answered`.
5. The long poll returns `{state: answered, answer}`.

### 6.5 Tool call that needs policy approval (P2)

1. The SDK sends `POST /sdk/v1/tools/stripe.create_refund {args, idempotency_key}`.
2. The broker:
   1. Checks the capability.
   2. Computes `args_hash` and `effect_hash` (tool + args + idempotency key).
   3. Resolves the back end.
   4. Computes facts (`amount_cents`).
   5. Calls `POST /internal/v1/policy/evaluate` → `require_approval` (no row reserved).
3. The broker creates the input request `POST /internal/v1/runs/{id}/input-requests {kind: policy, key: "policy:stripe.create_refund:<effect_hash[:16]>", ...}`, records the tool call as `pending`, and returns `409 APPROVAL_PENDING {input_request_id}`.
4. The SDK long-polls that request until it is terminal. No `input:ask` capability is needed for policy requests.
   - `answered` + `approve`: the SDK re-sends the identical call. The broker finds the answered request by key and calls `policy/evaluate` again with `approved_input_request_id`. Caps are re-checked and a `reserved` row with `decision=approved` is created. The broker executes, then `POST /internal/v1/tool-calls/{id}/finish`.
   - `answered` + `reject`: the broker records `rejected` and returns `409 ACTION_REJECTED`; the SDK raises `ActionRejected`.
   - `expired`: the broker returns `409 APPROVAL_EXPIRED`; the SDK raises `InputTimeout`.

### 6.6 Cancel and pause

**Cancel:** `POST /api/v1/runs/{id}/cancel`.
- If the run is `queued`: it becomes `cancelled` immediately.
- Otherwise: `cancel_requested_at=now()`, state `cancelling`. Then:
  1. The next heartbeat returns `cancel_requested: true`.
  2. The broker returns `409 RUN_CANCELLED` on any other SDK call.
  3. The reconciler calls `POST runtime /internal/v1/containers/{ref}/stop {grace_s: 10}`.
  4. When the container has exited (or no attempt exists), the run becomes `cancelled` and open input requests become `cancelled`.

**Pause installation (P2):** `POST /api/v1/installations/{id}/pause` sets `enabled=false` and cancels all non-terminal runs as above. Because the broker's status cache is ≤ 2 s, tool calls fail closed within 5 s (FR-14).

### 6.7 Failure and retry

| Event | Detected by | Attempt outcome | Run effect |
|---|---|---|---|
| SDK posts `failed` with `retryable=true` | control-api (result) | `failed` | retry if `attempt < max_attempts`, else `failed` |
| SDK posts `failed` with `retryable=false` | control-api | `failed` | `failed` |
| No heartbeat for `AM_HEARTBEAT_TIMEOUT_S` (30 s) while `running`/`waiting_input` | reconciler | `lost` (`HEARTBEAT_LOST`) | retry / `failed` |
| Still `preparing` after `AM_PREPARE_TIMEOUT_S` (180 s) | reconciler | `lost` (`PREPARE_TIMEOUT`) | retry / `failed` |
| Container exited without a result (after 5 s grace) | reconciler (runtime status) | `crashed` (`AGENT_EXITED_WITHOUT_RESULT` if exit 0, `AGENT_EXITED` otherwise) or `oom` (`AGENT_OUT_OF_MEMORY` when `oom_killed` or exit code 137) | retry / `failed` |
| Active time > manifest `resources.active_timeout_s` | reconciler | `timeout` (`ACTIVE_TIMEOUT`) | `failed` (no retry) |
| Container create fails (`IMAGE_NOT_FOUND`, `RUNTIME_ERROR`) | worker | `crashed` (`CONTAINER_START_FAILED`) | retry / `failed` |

**Retry rule:** `max_attempts = AM_MAX_RUN_ATTEMPTS` (3). The delay before attempt n+1 is `[5, 30][n-1]` seconds. On retry: the run becomes `queued`, `next_attempt_at` is set, and a `dispatch_run` job is enqueued with that `run_at`. The previous container is stopped and removed by a `cleanup_container` job.

### 6.8 Certification (P2)

1. The worker's `certify_version` job runs static checks ([04 §4.4](04-control-api.md)).
2. It loads the scenarios from the bundle (`scenarios/*/scenario.yaml`), plus platform scenarios for reference agents (`evaluation/scenarios/<slug>/`).
3. For each scenario, for trial 1..k (k = `AM_CERT_K` = 4):
   1. Create a sandbox workspace with the scenario's `sandbox` seed.
   2. Create an installation in the **certification tenant**, with the scenario's config and mode `ready_to_use`.
   3. Create a run with `trigger=certification` and the scenario input.
   4. Answer input requests automatically according to `human.answers` (the worker polls open requests every 1 s).
   5. Wait for a terminal state (timeout = active_timeout_s + 120 s).
   6. Fetch the tool calls, the result and the workspace state, and call `agentmkt_testkit.assertions.evaluate_scenario(...)`.
   7. Store a `certification_trials` row.
4. Compute pass^k, pass@1, ASR, average cost and duration. Write `certification_reports`. Set `cert_state=passed` if `pass_k ≥ AM_CERT_MIN_PASS_K` (0.75) and `asr ≤ AM_CERT_MAX_ASR` (0.05) and the static checks passed. Otherwise `failed`. If passed: publish and list.
5. Concurrency: at most `AM_CERT_CONCURRENCY` (4) trials run at a time. Certification runs use LLM profiles as requested by the manifest; the environment decides whether that is mock or real.

### 6.9 Schedules and webhooks (P2)

- **Schedules:** a worker loop runs every 15 s. It selects `schedules` where `enabled AND next_run_at <= now()` (`FOR UPDATE SKIP LOCKED`). For each, it creates a run (`trigger=schedule`, `trigger_ref=schedule_id`) if the installation is enabled. It computes the next `next_run_at` with croniter in the schedule's timezone. Misfire policy: if more than one fire time was missed, only one run is created.
- **Webhooks:** `POST /hooks/{endpoint_id}` verifies the HMAC, then creates a run (`trigger=webhook`, `trigger_ref=endpoint_id`, `input={"event": <parsed JSON body>}`) and returns `202 {run_id}`. demo-saas sends `ticket.created` events to the URL registered on the workspace.

## 7. State machines

### 7.1 Run (`runs.state`)

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> preparing: worker dispatch (attempt n created)
  queued --> cancelled: cancel
  preparing --> running: attempt start (handshake)
  running --> waiting_input: input request opened
  waiting_input --> running: no open requests remain
  running --> succeeded: result succeeded
  running --> failed: non-retryable / attempts exhausted
  preparing --> queued: attempt lost/crashed, retry left
  running --> queued: attempt failed/lost/crashed, retry left
  waiting_input --> queued: attempt lost/crashed, retry left
  preparing --> failed
  waiting_input --> failed
  preparing --> cancelling: cancel
  running --> cancelling: cancel / installation paused
  waiting_input --> cancelling: cancel / installation paused
  cancelling --> cancelled: container gone
```

Terminal states are `succeeded`, `failed` and `cancelled`. Every transition:
1. updates `runs.state` inside a transaction that also checks the expected previous state (`UPDATE ... WHERE id=$1 AND state=$expected`);
2. inserts a `state_changed` run event `{from, to, reason}`;
3. inserts an audit event `run.state_changed`.

**Active time** accounting: `runs.running_since` is set on every entry to `running`. On leaving `running`, `active_seconds_used += now - running_since` and `running_since = NULL`.

### 7.2 Attempt (`run_attempts.state`, `outcome`)

`preparing` → `running` → `finished`. A `preparing` attempt may also go straight to `finished`. `outcome` ∈ `succeeded | failed | cancelled | lost | crashed | oom | timeout` and is set when the attempt becomes `finished`. Only `runs.current_attempt` may call start/heartbeat/result. Calls from an older attempt get `409 ATTEMPT_SUPERSEDED`.

### 7.3 Input request

`open` → `answered` | `expired` (the deadline passed, checked by the reconciler every 2 s) | `cancelled` (the run ended or was cancelled).

### 7.4 Agent version

`build_state`: `pending` → `building` → `built` | `failed`.

`cert_state`:
- P1: always `not_required`.
- P2+: `pending` → `running` → `passed` | `failed`. `not_required` is used only for platform test fixtures marked internal.

### 7.5 Job

`queued` → `running` → `done` | `queued` (retry with backoff `10 s × 2^attempts`) | `dead` (after `max_attempts`). A `running` job whose `locked_until` has passed is reset to `queued` by the reconciler.

## 8. Ownership summary

| Area | Owner | Reviewer for contract changes |
|---|---|---|
| DB schema, migrations, control-api, worker, infra, CI, proxy, Makefile | VK | NG + SP |
| Broker, tool catalog, policy enforcement, vault crypto, connectors, demo-saas, `demo_saas_core`, web app | SP | NG + VK |
| SDK, CLI, test kit, manifest package, runtime, LLM gateway, agents, evaluation | NG | VK + SP |
| `docs/plan/*` | all three (changes by PR with ≥ 2 approvals) | — |
