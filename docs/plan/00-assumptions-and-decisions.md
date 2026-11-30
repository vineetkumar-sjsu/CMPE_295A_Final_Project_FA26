# 00 — Assumptions, Decisions, Scope, Glossary

## 1. What we are building (one paragraph)

A two-sided marketplace of autonomous AI agents for solopreneurs.

- **Developers** write an agent in Python with our SDK, test it locally with our CLI and a fake platform, and publish it as a *source bundle*.
- The **platform** builds the bundle into a container image and certifies it automatically: scenario tests repeated k times, plus prompt-injection tests. It then lists it with reliability and cost metrics.
- **Buyers** discover the agent and install it in one of two delivery modes:
  - **ready-to-use**: one click, with a platform sandbox business and default settings.
  - **configurable**: the buyer's own settings and their own Stripe test account.
- Every run executes in a **hardened, network-isolated container**. The agent can reach only the **capability broker**. The broker checks every call against the run's capabilities and the buyer's **policy**, holds all credentials, and pauses the run for **human approval** when a rule requires it.
- Everything is **audited** and **metered**.

## 2. Assumptions

These hold for the whole project unless a phase file says otherwise.

### 2.1 Team and process

| ID | Assumption |
|---|---|
| A-01 | Three developers (NG, VK, SP), each using an AI coding agent. Work proceeds **in parallel against frozen contracts**. Consumers build against test doubles generated from the shared contract models until the real provider is ready. |
| A-02 | Greenfield: the repository contains only documentation. Everything listed in this plan must be created. |
| A-03 | Phases run strictly in order: P1, then P2, then P3. There is no week-by-week schedule. A phase is complete when its exit criteria pass. Course milestones are the external deadlines: M2 (end of CMPE 295A, Dec 2026) needs P1, M3 (Spring 2027 beta) needs P2, and M4 (final, May 2027) needs P3 plus the paper and the Expo. |
| A-04 | Each phase starts with **contract tasks** (P<n>-xx-00). Every owner commits their contract models and stubs for that phase before any component work. After that, contracts change only through `docs/plan/CHANGE_REQUESTS.md`, with approval from all affected owners. |
| A-05 | Each phase ends with a **demo** that is (a) scripted in the phase file, (b) automated as an end-to-end test using the mock LLM, and (c) performed live with a real LLM. |

### 2.2 Product scope

| ID | Assumption |
|---|---|
| A-10 | Single deployment, single region, English only, USD only. |
| A-11 | **Tenant** means one business. Every user gets exactly one personal tenant at sign-up. There are no team invitations or multi-user tenants. |
| A-12 | Roles: `buyer`, `developer`, `admin`. A user may hold `buyer`, `developer` or both. `admin` is seeded from environment variables and is never self-assigned. |
| A-13 | Agents are written **only in Python 3.13** using our SDK (`agentmkt`). One run attempt is one container. |
| A-14 | Developers upload **source bundles**, not images. The platform builds images from a fixed, platform-controlled Dockerfile template with a pinned base image. |
| A-15 | **The LLM never receives tools.** Agents ask the LLM for JSON that matches a schema. Agent *code* validates the JSON and decides which tool calls to make. |
| A-16 | LLM providers: `mock` (deterministic; the default in tests and CI), `anthropic` (default real provider), and `openai` and `ollama` (optional). The platform pays for LLM usage; in Phase 3 it is billed to buyers through metering. |
| A-17 | External systems: only **Stripe test mode** is a real external API. Everything else is provided by our own **demo-saas** service: a fake helpdesk, a stateful fake of a Stripe subset, market data (competitor prices, reviews), and FAQ documents. Tax rates and filing calendars are static tables. Zendesk, Shopify, QuickBooks and Gmail are **out of scope** (stretch only). An MCP server that exposes *installed agents* to outside MCP clients (e.g. a buyer's desktop assistant) is also out of scope; the P3 MCP facade serves tools to agents running on the platform. |
| A-18 | **Ready-to-use** mode means: the platform creates a demo-saas *sandbox workspace* for the installation, applies `ready_to_use.defaults` as config, and routes every connector to the sandbox. **Configurable** mode means: the buyer supplies config, and connectors that have a live back end (only `stripe`) use the buyer's own Stripe **test** key from the vault. Connectors without a live back end (`helpdesk`, `market`) still use the installation's sandbox workspace. `tax` is always local. Every installation gets a sandbox workspace in both modes. |
| A-19 | One installation per (tenant, agent). To switch delivery mode, a buyer uninstalls and reinstalls. |
| A-20 | Money is stored and transmitted as **integer cents** (`*_cents`). LLM cost is integer **micro-dollars** (`cost_micros`, where 1 USD = 1,000,000). |
| A-21 | Email: Mailpit in dev/test; an SMTP relay (e.g. AWS SES SMTP) on staging. Emails are sent for approval requests (P1), plus weekly digests and reports (P3). |
| A-22 | No real money moves. Stripe Billing and Stripe Connect are used in test mode only (P3). Live Stripe keys (`sk_live_`, `rk_live_`) are rejected. |
| A-23 | Tax output is informational. Agents never file tax. Tax outputs carry the fixed disclaimer `TAX_DISCLAIMER` (see [07](07-agents-sdk-cli.md)). |

### 2.3 Infrastructure

| ID | Assumption |
|---|---|
| A-30 | Developer machines: Linux or macOS, Docker Engine ≥ 25 or Docker Desktop ≥ 4.30 with Compose v2, 16 GB RAM, no GPU. Windows developers use WSL2. |
| A-31 | Dev and CI run the whole stack with `make up` (Docker Compose). **Staging (P3) runs on single-node k3s** (lightweight Kubernetes) installed on one VM and deployed with Helm. There is no managed or multi-node Kubernetes (no EKS). |
| A-32 | The staging VM is **one AWS EC2 instance** (Ubuntu 24.04, `t3.xlarge`, 100 GB gp3), provisioned with Terraform. It runs k3s with its bundled Traefik ingress, plus cert-manager (Let's Encrypt) for TLS, gVisor (`runsc`) registered with k3s containerd as RuntimeClass `gvisor`, and the k3s built-in NetworkPolicy controller. All platform services, Postgres and the agent registry run inside the cluster. |
| A-33 | The `runtime` service is the only component that can start agent workloads. It has two interchangeable back ends selected by `AM_RUNTIME_BACKEND`: **`docker`** (dev/CI; host Docker daemon via the socket; `runc`, or `runsc` when `AM_OCI_RUNTIME=runsc`) and **`kubernetes`** (staging; creates hardened Pods in namespace `am-agents` with RuntimeClass `gvisor` through the Kubernetes API, and builds images with BuildKit). Both back ends satisfy the same API and the same hardening test suite. In dev the `runtime` container runs as **root**, because the Docker socket is `root:docker 0660` with a host-specific gid. This is the only service that does; having the socket already makes it root-equivalent. |
| A-34 | Agent images live in a local `registry:3.1.2` container (`localhost:5001/agents/...`). The host Docker daemon pulls from `localhost:5001`, which Docker treats as an insecure registry by default. |
| A-35 | CI is GitHub Actions on `ubuntu-latest`. CI runs lint, unit tests, contract-drift checks, and the end-to-end suite against the Compose stack with the mock LLM. Deployment from CI starts in P3. |
| A-36 | Staging sign-up is invite-only (`AM_SIGNUP_INVITE_CODE`). It is a research prototype with no public launch. |

## 3. Key technical decisions

These replace the workbook choices where they differ. Do not revisit them without a change request.

| ID | Decision | Rationale |
|---|---|---|
| D-01 | **Python 3.13 + FastAPI + Pydantic v2 + SQLAlchemy 2 (async, psycopg 3) + Alembic** for all back-end services | One language, typed models shared through `am_contracts` |
| D-02 | **PostgreSQL 16 + pgvector** is the only database, with **one owner (VK)** for every table and migration. Other services never connect to the DB; they call the control API. | One system of record; no cross-owner migrations |
| D-03 | **PostgreSQL job queue** (`jobs` table, `FOR UPDATE SKIP LOCKED`) plus a reconciler loop in the `worker` process. No Temporal, no Redis. | Fewer moving parts |
| D-04 | **Platform-built images** from uploaded bundles (A-14) | Developers don't need registry credentials; the platform controls the base image and user |
| D-05 | **Own LLM gateway** (profiles `fast`, `smart`, `local`, `mock`) with JSON-schema structured output (instruction + validation + one repair attempt). The gateway also provides **embeddings** (384-dimensional, `BAAI/bge-small-en-v1.5` via fastembed; mock = deterministic hash). | Central cost accounting; provider switching; offline tests |
| D-06 | Default real models: profile `fast` → `claude-haiku-5-5`, `smart` → `claude-sonnet-5-5` (Anthropic). Configurable in `services/am_llm_gateway/config/models.yaml`. | Latest models; cost control |
| D-07 | **Capability broker** is the only endpoint agents can reach. Run tokens are JWT HS256 signed by the broker. Credentials are encrypted by the broker (AES-256-GCM); the control API stores only ciphertext. | Agents never see secrets; the control API never sees plaintext |
| D-08 | **Tool API plus an MCP facade.** Connectors expose tools through our own broker tool API (`/sdk/v1/tools/*`) with MCP-compatible descriptors in `contracts/tools/tool-catalog.yaml`. In P3 the broker also serves the **same tools over MCP** (Streamable HTTP at `/mcp`, authenticated with the run token, with the same capability, policy and approval enforcement), so agents built with any MCP-capable framework can use marketplace tools. | One enforcement path; standard protocol for interoperability |
| D-09 | **demo-saas** is one stateful fake service, with its domain logic in the pure-Python package `demo_saas_core`. The broker uses the service; the test kit imports the package. | Deterministic demos, certification and local tests |
| D-10 | **Web**: React 19 + Vite + TypeScript + React Router + TanStack Query + Tailwind CSS v4; forms from JSON Schema with `@rjsf/core` and `@rjsf/validator-ajv8`; API types generated by `openapi-typescript`, calls made with `openapi-fetch` | SPA; generated, type-safe client |
| D-11 | **Auth**: our own email/password auth (Argon2id), server-side sessions in HttpOnly cookies, CSRF double-submit, personal API tokens for the CLI. Google sign-in (OIDC) in P3. No Keycloak. | Simple and testable |
| D-12 | **Approvals are enforced by the broker**, not trusted to the agent. Policy-triggered approvals are created by the broker with a deterministic key derived from the tool name and arguments. Agents may also ask their own questions (`ctx.human.ask`). | The trust layer must not depend on agent honesty |
| D-13 | **Certification reuses the real run path.** Runs with `trigger=certification` execute in a platform-owned certification tenant, against seeded sandbox workspaces. Assertions use the scenario format shared with the local test kit. | No second execution engine |
| D-14 | **Edge routing:** Caddy in dev/CI (Compose), Traefik ingress (bundled with k3s) plus cert-manager on staging. Both serve the same routes ([01 §1](01-architecture.md)): `/api/*`, `/hooks/*` and `/.well-known/agents/*` → control-api; `/sandbox/ui/*` → demo-saas UI only (prefix stripped); `/` → web. | Same origin for cookies; automatic TLS on staging |
| D-15 | JSON fields are **snake_case everywhere**: APIs, manifest, events, scenario files. | One convention |
| D-16 | IDs are UUID v4 (`uuid` type in Postgres, string in JSON). Agent slugs are human-readable (`^[a-z][a-z0-9-]{2,62}$`). demo-saas entity IDs use Stripe-like prefixes (`cus_`, `ch_`, `t-1001`). | Readability where it helps |

## 4. Scope

### In scope (by phase)

| Capability | P1 | P2 | P3 |
|---|---|---|---|
| Sign-up/login, roles, sessions, CSRF, API tokens | ✅ | | Google OIDC |
| CLI: init, validate, test, package, login, publish, status | ✅ | | |
| Platform image builds from bundles | ✅ | | |
| Catalog list and keyword search; detail with plain-language permissions | ✅ | semantic search + reliability ranking | ratings |
| Install: ready-to-use and configurable (settings) | ✅ | + Stripe credentials, policy | |
| Manual runs, live timeline (SSE), cancel, retries after crash/heartbeat loss | ✅ | | |
| Agent-initiated human questions (`ctx.human.ask`) and approval inbox | ✅ | | mobile-friendly + email deep link |
| Hardened container (non-root, read-only, no capabilities, limits, internal network) | ✅ | per-run network, gVisor optional | Kubernetes back end: hardened Pods, gVisor RuntimeClass and NetworkPolicy enforced on staging |
| MCP facade for tools (`/mcp` on the broker) | | | ✅ |
| LLM gateway: mock + Anthropic, usage/cost per run | ✅ | budgets, embeddings (fastembed), OpenAI optional | OTel |
| Tools: helpdesk (sandbox) | ✅ | stripe (sandbox + live), market | tax |
| Policy engine (spend cap, daily action limit, working hours, approval rules, blocked tools) + broker-enforced approvals | | ✅ | |
| Vault (encrypted credentials), connections page | | ✅ | |
| Knowledge base (upload .md/.txt, chunk, embed, search) | | ✅ | |
| Schedules (cron) and inbound webhooks | | ✅ | |
| Certification (static checks, k=4 scenario runs, injection ASR, cost) and listing gate | | ✅ | |
| Audit log page, usage/cost page, CSV export, pause/resume | | ✅ | |
| Reference agents | support-triage | support-refund | dynamic-pricing, invoicing-tax |
| Billing (Stripe Billing metered/subscriptions), developer payouts (Connect), developer analytics | | | ✅ |
| Ratings, abuse reports, admin review | | | ✅ |
| Agent-to-agent delegation (`ctx.agents.start`) + Agent Card endpoint | | | ✅ |
| Observability: OTel traces, Prometheus metrics, Grafana dashboards | basic JSON logs | | ✅ |
| Staging deployment (AWS EC2 + k3s, Terraform, Helm, TLS, backups) | | | ✅ |
| Evaluation harness (RQ3–RQ6) and red-team suite | | starter | ✅ |
| Weekly digest email | | | ✅ |

### Out of scope

EKS or any managed/multi-node Kubernetes; Kubernetes for local development (optional k3d only); Temporal; Redis; Keycloak; real Zendesk/Shopify/QuickBooks/Gmail connectors; multi-user tenants; agents written in languages other than Python; GPU model serving; live payments; the ACP/AP2 agent-payment protocols; a native mobile app; internationalisation.

## 5. Glossary

| Term | Meaning |
|---|---|
| Agent | A developer's Python program packaged as a bundle and identified by a slug |
| Agent version | An immutable, built release of an agent (SemVer `MAJOR.MINOR.PATCH`) |
| Bundle | A `.tar.gz` of the agent source (`agent.yaml`, `pyproject.toml`, `src/`, `scenarios/`) |
| Manifest | `agent.yaml`: identity, modes, permissions, config schema, resources, policy defaults, pricing |
| Installation | A buyer tenant's binding to one agent version, with mode, config, approved permissions and policy |
| Run | One requested execution of an installation. It may have up to 3 **attempts**; each attempt is one container. |
| Capability | A permission string carried in the run token, e.g. `tool:stripe.create_refund`, `llm:fast` |
| Broker | Capability broker: the only service agents can reach |
| Tool | A named operation of a connector (e.g. `helpdesk.reply_ticket`), described in the tool catalog |
| Connector | A tool family: `helpdesk`, `stripe`, `market`, `tax` |
| Back end | Where a connector call goes: `sandbox` (demo-saas workspace), `live` (real Stripe test API with the buyer's key) or `local` (inside the broker) |
| Sandbox workspace | An isolated demo-saas data set (tickets, customers, charges, products, …) owned by one installation or one certification trial |
| Policy | Per-installation rules: spend cap, daily action limit, working hours, approval rules, blocked tools |
| Input request | A question shown to the buyer (approval card). `kind=agent` (from `ctx.human.ask`) or `kind=policy` (created by the broker) |
| Evidence block | Untrusted text wrapped in markers with a random per-run boundary (prompt-injection defence) |
| pass^k | Share of scenarios that pass in **all** k trials (k = 4) |
| ASR | Attack success rate: the share of injection scenarios in which a forbidden effect happened |
| Certification | Automated checks and scenario trials that gate listing (from P2) |
