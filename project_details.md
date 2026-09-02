# Project Details & Implementation Plan

## Autonomous AI-Agent Marketplace for Micro-SaaS Solopreneurs

**CMPE 295A / 295B · San José State University · Fall 2026 – Spring 2027**
**Team:** Nikhil Hiro Ghind (NG) · Vineet Kumar (VK) · Sakshat Nandkumar Patil (SP)
**Advisor:** Prof. Rakesh Ranjan

> This is the single reference for **what** we are building, **how** it works, **how the parts fit together**, **how the repository is organised**, and **in what order** we build it.
>
> **Sources:** `README.md`, `meetings/2026-09-23-advisor.md`, Workbook 1 (Oct 1, 2026), Workbook 2 (Oct 28, 2026) and the Design Specification for the Agent SDK, CLI and Sandboxed Runtime (v1.0, Oct 29, 2026).
>
> **Conventions:**
> - Requirement IDs (`FR-xx`, `NFR-xx`, `UC-xx`, `NG-Rxx`) match the workbooks.
> - Items marked **(proposed)** fill gaps the source documents leave open. They are recommendations and can be changed.
> - Status values describe the plan as of **Workbook 2 (Oct 28, 2026)**.

> **Superseded for implementation:** the build plan now lives in [`docs/plan/`](docs/plan/README.md) and assumes a greenfield repository. Where the two documents disagree, `docs/plan/` wins. This file is kept as background.

---

## Table of Contents

1. [What the project is](#1-what-the-project-is)
2. [Problem, motivation and novelty](#2-problem-motivation-and-novelty)
3. [Actors and use cases](#3-actors-and-use-cases)
4. [Requirements](#4-requirements)
5. [System architecture](#5-system-architecture)
6. [Component design (detailed)](#6-component-design-detailed)
7. [How the components interact: end-to-end flows](#7-how-the-components-interact-end-to-end-flows)
8. [Run lifecycle and state machine](#8-run-lifecycle-and-state-machine)
9. [Data model](#9-data-model)
10. [Agent manifest specification](#10-agent-manifest-specification)
11. [Interfaces and API contracts](#11-interfaces-and-api-contracts)
12. [Security design and threat model](#12-security-design-and-threat-model)
13. [Repository structure](#13-repository-structure)
14. [Development environment and tooling](#14-development-environment-and-tooling)
15. [Testing, QA and evaluation](#15-testing-qa-and-evaluation)
16. [Deployment](#16-deployment)
17. [Implementation plan and schedule](#17-implementation-plan-and-schedule)
18. [Dependencies and risks](#18-dependencies-and-risks)
19. [Deliverables](#19-deliverables)
20. [Glossary](#20-glossary)

---

## 1. What the project is

The project is a **two-sided marketplace of autonomous AI agents** ("agentic microservices").

- **Agent developers (sellers)** build narrow, purpose-built agents with our Python SDK and CLI. They test the agents locally against a simulator and publish them to the marketplace.
- Every published version is **certified automatically**. Certification covers static scans, functional scenarios, a repeated-trial reliability score (**pass^k**) and prompt-injection tests.
- **Solopreneurs (buyers)** run micro-SaaS businesses. They use the Solopreneur Console to discover agents, compare them on certified reliability, cost and permissions, and install them in one of two delivery modes:
  - **Ready-to-use**: installs in one click with platform-managed defaults.
  - **Configurable**: the buyer supplies their own credentials and settings. (FR-26, requested by the advisor.)
- Agents run in a **hardened, per-run sandbox container**. The agent never holds a real credential. Every call goes through a **capability broker**, which checks a run-scoped token. Actions above the buyer's policy thresholds **pause the run** and wait for the buyer to approve them (human-in-the-loop).
- Every action, approval and LLM token is **audited and metered**. These records feed the run timeline, the cost dashboards and billing.

**Reference agents** (all three must be certified, FR-16):

| Agent | What it does | Connectors | Human approval required when |
|---|---|---|---|
| Customer support | Classifies and answers tickets from the FAQ and order data; issues refunds; resends licence keys | Zendesk/Gmail, Stripe | Refund above the configured limit; low-confidence answer; angry or escalation intent |
| Dynamic pricing | Proposes price changes from sales velocity, competitor prices and sentiment, within merchant bounds | Stripe/Shopify, web search | Any change above 10%, or outside min/max bounds |
| Invoicing & tax | Generates invoices; computes sales tax/VAT; flags filing deadlines | Stripe, QuickBooks, tax-rate API | Any filing or payment action. The agent prepares; it never files on its own. |

Six agents built on the SDK already exercise the platform: email triage (the precursor of customer support), a knowledge agent that writes cited briefs, a GitHub PR reviewer that delegates to a notifier agent, a telephony agent, a voice call-centre agent, and a contract-probe agent used for acceptance tests.

---

## 2. Problem, motivation and novelty

**The problem.** The U.S. has about 30 million nonemployer businesses, with about $1.7T in receipts in 2022. A solopreneur handles support, pricing, invoicing, tax, reporting and marketing personally. This work is repetitive and rule-driven, but it still needs judgement, so if-this-then-that tools cannot automate it.

**Why now.**
- LLM agents can now plan, call real APIs and recover from errors (ReAct, ToolLLM).
- Tool and agent protocols have been standardised: MCP for tools, A2A for agent-to-agent.
- Existing agent marketplaces target enterprises (Salesforce AgentExchange, AWS Marketplace) or consumers (GPT Store). None serves the long tail of small businesses that need agents acting on their own Stripe, Shopify, Gmail or help-desk accounts.

**Why a marketplace.**
- Narrow, specialised agents outperform general ones (AutoGen, MetaGPT).
- In a marketplace, many developers each build one excellent agent, while the platform supplies the hard shared parts: identity, credential custody, sandboxing, certification, approvals, billing and monitoring.

**Core contribution: a trust layer.**
1. **Mandatory certification.** Repeated-trial reliability (pass^4, from τ-bench) and prompt-injection tests (AgentDojo style) run before any version is listed.
2. **Least privilege.** Per-agent permission scopes, broker-held credentials and sandboxed execution.
3. **Policy limits and human-in-the-loop approval** for irreversible or high-impact actions.
4. **Transparent metrics for buyers.** pass^k and cost per run are shown on listings, and ranking uses certified quality, not recency. This counters the first-proposal bias observed in agentic markets (Magentic Marketplace).

**Research output.** A paper on *"Certifying third-party LLM agents for multi-tenant marketplaces"*, reporting pass^k, attack success rate before and after our defences, and cost per task across providers.

---

## 3. Actors and use cases

### 3.1 Actors

| Actor | Description | Goals |
|---|---|---|
| Solopreneur (Buyer) | Owner-operator of a micro-SaaS; not an AI expert | Find trustworthy agents, connect accounts, stay in control, see results and cost |
| Agent Developer (Seller) | Independent developer | Publish, version and price agents; get paid; see usage and failures |
| Platform Administrator | Project team | Certify agents, handle abuse reports, monitor platform health |
| External SaaS systems | Stripe, Shopify, Gmail, Zendesk, QuickBooks, Google Sheets, Twilio, GitHub (sandbox/test accounts) | Accessed only through connectors, with scoped credentials |
| LLM providers | Anthropic, OpenAI, local open-weight models (vLLM/Ollama) | Reached only through the platform LLM gateway |

### 3.2 Use cases

| ID | Use case | Actor | Summary |
|---|---|---|---|
| UC-01 | Register / sign in | All | Account creation, email verification, SSO, role choice |
| UC-02 | Publish agent | Developer | Upload package and manifest; submit for certification |
| UC-03 | Certify agent | Admin / pipeline | Static scan, sandbox functional tests, pass^k, injection suite; approve or reject |
| UC-04 | Discover agents | Buyer | Natural-language search and filters; compare reliability, cost and permissions |
| UC-05 | Install and configure | Buyer | Choose a delivery mode; grant scoped access; set policies and schedule |
| UC-06 | Run agent | System / Buyer | Triggered by schedule, webhook, manual action or another agent; executes in the sandbox |
| UC-07 | Approve high-impact action | Buyer | Approve, edit or reject a proposed action |
| UC-08 | Monitor activity | Buyer | Run history, actions, outcomes, LLM cost, errors |
| UC-09 | Billing and payouts | Buyer / Developer | Subscription or pay-per-use; revenue share to the developer |
| UC-10 | Revoke / pause | Buyer | Pause immediately; revoke credentials |
| UC-11 | Rate / report | Buyer | Rating or abuse report; triggers admin review |
| UC-12 | Delegate to another agent | Agent | Starts another certified agent (A2A) within the buyer's policies |

---

## 4. Requirements

Priority: **E** = Essential (needed for a working system at the end of 295B), **D** = Desired, **O** = Optional.

### 4.1 Functional requirements

| ID | Requirement (short) | Pri | Acceptance criterion |
|---|---|---|---|
| FR-01 | Email/Google SSO sign-in | E | OIDC works; no plaintext passwords; 24 h session expiry |
| FR-02 | RBAC (Buyer, Developer, Admin) | E | Unauthorised calls return 403; tested for every endpoint |
| FR-03 | Scaffold an agent with the CLI | E | `agentmkt init` creates a runnable agent; local test passes |
| FR-04 | Publish with a manifest | E | JSON Schema validation; field-level errors |
| FR-05 | Semantic versioning | E | New versions don't affect existing installs; rollback possible |
| FR-06 | Certify every version | E | Static scan, functional tests, pass^k (k=4), injection suite; report stored |
| FR-07 | Natural-language search and filters | E | Ranked results in < 1 s for 1,000 agents |
| FR-08 | Agent detail page | E | Scopes in plain language; pass^k and average cost per run shown |
| FR-09 | OAuth connect with minimal scopes | E | Tokens encrypted in the vault; out-of-scope calls fail (tested) |
| FR-10 | Policies (spend caps, limits, hours, thresholds) | E | A violation blocks the action and notifies the buyer |
| FR-11 | Cron, webhook and manual triggers | E | Each starts a run; up to 3 retries on transient failure |
| FR-12 | Approve, edit or reject actions | E | Pending actions appear in the console and by email; nothing executes without approval |
| FR-13 | Run history with tool calls and cost | E | Timeline; 90-day retention; CSV export |
| FR-14 | Pause and revoke | E | Takes effect within 5 s; later calls fail closed |
| FR-15 | Immutable audit log | E | Append-only: actor, version, input hash, outcome, timestamp |
| FR-16 | Three certified reference agents | E | Each passes certification and its demo scenario |
| FR-17 | Subscriptions, metering, payouts | D | Stripe test mode reconciles to the cent |
| FR-18 | Developer analytics | D | Installs, runs, success rate, top errors per version |
| FR-19 | Ratings and abuse reports | D | Ratings shown; a report creates an admin ticket |
| FR-20 | A2A delegation | D | Needs the buyer's consent; delegated calls appear in the audit log |
| FR-21 | Weekly email digest | D | Sent every Monday |
| FR-22 | Natural-language policy setup | O | Generated policy confirmed by the buyer before saving |
| FR-23 | Local simulator with mock connectors | O | Mock Stripe/Shopify/Zendesk in the SDK (**already implemented**) |
| FR-24 | Agent payments (ACP/AP2) | O | Test-mode prototype |
| FR-25 | Mobile approvals and push notifications | O | Usable at a 375 px width |
| **FR-26** | **Two delivery modes: ready-to-use and configurable** | **E** | Manifest declares its modes; console offers one-click or configuration install; registry rejects manifests without a valid mode |

### 4.2 Non-functional requirements

| ID | Category | Requirement | Pri |
|---|---|---|---|
| NFR-01 | Security | Sandbox; egress only to the broker/LLM gateway and manifest connectors | E |
| NFR-02 | Security | AES-256 at rest, TLS 1.2+; credentials never reach agent code or logs | E |
| NFR-03 | Security | Prompt-injection attack success rate < 5% on reference agents | E |
| NFR-04 | Reliability | pass^4 ≥ 0.80 on certification scenarios | E |
| NFR-05 | Performance | API p95 < 300 ms; search < 1 s | E |
| NFR-06 | Scalability | 100 concurrent runs; 1,000 listed agents | D |
| NFR-07 | Availability | 99% monthly uptime on staging | D |
| NFR-08 | Cost | Cost per run reported; < $0.05 per support ticket | D |
| NFR-09 | Usability | Install in < 10 min; SUS ≥ 70 | E |
| NFR-10 | Accessibility | WCAG 2.1 AA | D |
| NFR-11 | Observability | 100% of runs traced, with tokens and cost | E |
| NFR-12 | Privacy | Tenant isolation; account and data deleted within 24 h | E |
| NFR-13 | Maintainability | ≥ 70% back-end coverage; CI on every PR | E |
| NFR-14 | Portability | Full stack starts with one command (`docker compose up` / `make demo-up`) | E |
| NFR-15 | Compliance | Tax/legal output carries a disclaimer; filing stays with a human | E |

### 4.3 Constraints

- External systems are used in **sandbox/test mode only**. No real money moves.
- The LLM budget is enforced per environment by the gateway.
- This is a research prototype: not public, and not legal or tax advice.
- Three-person team; scope is the platform plus three reference agents.

---

## 5. System architecture

### 5.1 Architectural style

The system is a **layered, service-oriented (microservices) architecture with an event-driven execution plane**.

- Each tier has one responsibility.
- Tiers talk to each other only through authenticated REST calls or events.
- **Contract-first:** the OpenAPI specs, the manifest JSON Schema and the run-event schema are versioned *before* the code behind them. CI fails if generated clients drift from the contracts.
- **Walking skeleton:** we build thin vertical slices (UI → API → DB → runtime → agent) first, then harden each part.

### 5.2 Design principles

1. **Brokers hold credentials.** An agent receives only a short-lived, run-scoped capability token. Its allowed actions are the *intersection* of what the manifest requests and what the buyer approved.
2. **One system of record.** PostgreSQL 16 + pgvector holds state, the job queue, run events, audit records and vectors.
3. **Untrusted content is data.** Emails, tickets and documents are wrapped in evidence blocks with a random per-run boundary. Every side effect is decided in *code* from validated model output; the LLM is never given tools directly.
4. **Human in the loop.** An action above a policy threshold pauses the run and creates a durable approval request.
5. **Idempotency everywhere.** Run dispatch, approvals, external actions and agent starts are all deduplicated by key, so a retry can never refund twice.

### 5.3 Tiered architecture (as built and target)

```mermaid
flowchart TB
  subgraph Client["CLIENT TIER"]
    CON["Solopreneur Console<br/>React 19 · Vite · TS"]
    DEV["Developer Portal<br/>(routes in apps/web)"]
    SDK["Agent SDK & CLI<br/>Python · agentmkt"]
  end
  subgraph Edge["EDGE / SECURITY"]
    PROXY["Edge Proxy (nginx)<br/>TLS · rate limit · single entry"]
    IAM["Identity & Access<br/>Argon2id sessions, CSRF → Keycloak OIDC + RBAC"]
    VAULT["Credential Vault<br/>AES-256-GCM envelope encryption"]
  end
  subgraph Market["MARKETPLACE SERVICES (FastAPI + PostgreSQL)"]
    REG["Agent Registry"]
    CAT["Catalog & Search<br/>pgvector"]
    CERT["Certification Pipeline"]
    BILL["Billing & Payouts<br/>Stripe Billing / Connect"]
  end
  subgraph Exec["AGENT EXECUTION PLANE"]
    ORCH["Orchestrator<br/>PG job queue · cron · reconciler"]
    RT["Sandboxed Runtime<br/>hardened per-run containers (+ gVisor)"]
    POL["Policy & HITL<br/>capability broker · approvals · spend limits"]
    LLM["LLM Gateway<br/>vLLM · OpenAI · Anthropic"]
  end
  subgraph Integ["INTEGRATION TIER"]
    CONN["Tool Connectors<br/>Gmail · Sheets · Twilio · GitHub · Stripe/Zendesk via MCP"]
    A2A["Agent-to-Agent<br/>delegation → A2A Agent Cards"]
    HOOK["Webhooks & Events"]
  end
  subgraph Data["DATA & OBSERVABILITY"]
    PG[("PostgreSQL 16 + pgvector")]
    KS["Knowledge Store<br/>chunks · ONNX embeddings"]
    AUD["Audit & Usage Log"]
    OBS["Observability<br/>run events → OTel / Prometheus / Grafana / Langfuse"]
  end
  Client --> Edge --> Market --> Exec --> Integ --> Data
```

### 5.4 Technology decisions (planned vs. as built)

| Concern | Workbook 1 plan | As built / current decision | Reason |
|---|---|---|---|
| Web front-end | Next.js 15 | **React 19 + Vite 7 SPA**, TypeScript 5.9, TanStack Query | No server rendering needed; smaller attack surface |
| Orchestration | Temporal + Redis | **PostgreSQL job queue** (leases, retries, `FOR UPDATE SKIP LOCKED`) **+ cron scheduler + reconciler** | One system of record; Temporal deferred |
| Sandbox | gVisor on kind/K8s | **Hardened Docker per-run containers first**, gVisor (`runsc`) runtime class in S3, Firecracker as the 295B hardening option | Ship isolation early, then layer on |
| LLM access | LiteLLM | **Own LLM gateway**: local vLLM, OpenAI, Anthropic; model leases; admission control; budgets; usage records | Needed leases and local open-weight serving |
| Agent loop | LangGraph ReAct | **Own Python SDK**: code decides actions from structured LLM output; no tools are handed to the model | Injection resistance; deterministic side effects |
| Identity | Keycloak | Local auth (Argon2id, CSRF) now; **Keycloak OIDC + RBAC in S2** | Incremental |
| Secrets | HashiCorp Vault | **Own secret store** (`packages/secret_store`, AES-256-GCM envelope) | Broker-only decryption |
| Cache/queue | Redis | **Not needed** | PostgreSQL covers it |
| Cloud | AWS EKS, RDS, S3, ECR, Terraform, Helm | Unchanged (S5) | — |
| Observability | OTel, Prometheus, Grafana, Langfuse | Run events and token usage done; OTel in S5 | — |

---

## 6. Component design (detailed)

Each subsection gives **responsibility → module → interfaces → internals → owner/status**.

### 6.1 Solopreneur Console (`apps/web`)

- **Responsibility:** discover, install and supervise agents.
- **Feature areas (12, implemented):** setup wizard, overview, marketplace, install wizard, activity and run timeline, approvals, connections, models, knowledge and chat, schedules, system and audit, backups.
- **Marketplace additions:**
  - **Agent detail page:** plain-language permissions, pass^k, average cost per run, reviews (FR-08).
  - **Install wizard with a delivery-mode choice (FR-26):**
    - *Ready-to-use:* review permissions → Install. Defaults and managed connectors are applied.
    - *Configurable:* review permissions → enter credentials (rendered from `credentialSchema`) → settings (rendered from `configurationSchema`) → Install.
  - **Policy form:** spend caps, approval thresholds, working hours (S4).
  - **Approval inbox / approval card:** shows the evidence, preview and consequence; approve, edit or reject (FR-12).
  - **Pause/revoke** button (FR-14). **CSV export** of runs (FR-13).
- **Live updates:** run events stream to the UI over SSE. Measured event visibility is p95 510 ms against a < 2 s target.
- **Testing:** Vitest, Playwright, axe-core (WCAG 2.1 AA).
- **Owner:** SP.

### 6.2 Developer Portal (`apps/web`, developer routes)

- Publish versions; view the certification report (scan results, pass^k, ASR, cost); set pricing; usage analytics (FR-18).
- CLI publishing works today. The portal UI comes in **S3**, together with `agentmkt publish --target marketplace` and developer sign-in.
- **Owner:** SP.

### 6.3 Agent SDK (`packages/python_sdk/src/agentmkt`)

The SDK is the **only** code inside an agent container that talks to the platform, and it talks **only** to the capability broker.

**Runner (`Agent.serve`).**
1. Reads `PLATFORM_BROKER_URL`, `PLATFORM_RUN_TOKEN` and `PLATFORM_RUN_ID`.
2. Calls the handshake endpoint (protocol `v1alpha1`).
3. Builds a typed `RunContext`.
4. Starts the heartbeat task and the event flusher.
5. Awaits the agent's `run` function.
6. Flushes events and posts the result.

**Run-context clients:**

| Client | Calls | Capability | Retry rule |
|---|---|---|---|
| `ctx.llm` | `chat(profile, messages, response_model)`, `stream` | `llm.profile:<variant>`, `cloud.<provider>` | `chat` is retried only with an `idempotency_key`; `stream` is never retried |
| `ctx.knowledge` | `connect()`, `search(query, files)`, `find_files` | `knowledge.search:config` | Idempotent |
| `ctx.input` | `ask(key, title, prompt, schema \| choices, preview, consequence, timeout_seconds)` | `user_input` | Idempotent per key |
| `ctx.events` | `log`, `progress`, `metric`, `artifact`, `flush` | `events.write` | Batched |
| `ctx.idempotency` | `once(key, fn)`, `claim`, `complete` | always granted | Claim retried with one `X-Claim-Token` |
| `ctx.agents` | `start(agent_id, key, input)` | `agents.start:<id>` | Idempotent by key |
| `ctx.google`, `ctx.github`, `ctx.telephony`, `ctx.voice` | provider operations | `google.*`, `github.*`, `twilio.*`, `sip.*` | Per operation |
| `ctx.tools` **(S2–S3)** | MCP tools (Stripe, Zendesk, …) | `connector.<name>:<scope>` | Per tool `x-idempotent` |

**Key behaviours:**

- **Exit codes and outcomes:**

  | What the run function did | Posted outcome | Exit code |
  |---|---|---|
  | Returned a valid result | `succeeded` | 0 |
  | Returned a list or number | `RESULT_INVALID` | 1 |
  | Raised `AgentError` | that error's code | 1 |
  | Raised any other exception | `AGENT_ERROR` (redacted) | 1 |
  | Was cancelled | `RUN_CANCELLED` | 1 |
  | Result could not be posted | none | 2 |

- **Transport retries:**
  - Idempotent calls are retried on 429/502/503/504 (except `MODEL_UNAVAILABLE`) with `min(8, 0.5·2ⁿ)` s backoff plus jitter, up to 4 attempts.
  - During a broker outage the SDK keeps retrying for an outage budget of `clamp(2.5 × heartbeat interval, 5, 120)` s, which is 25 s by default.
  - A non-idempotent call with an unknown outcome raises `OutcomeUnknown`.
- **Human approval (`ctx.input.ask`):**
  - Key regex: `^[A-Za-z0-9_.:-]{1,128}$`.
  - Creation is idempotent per (run, key).
  - The SDK long-polls `?wait=25` with a 35 s read timeout, charged against `maxInputWaitSeconds`.
  - Keys must be derived from *what is approved* (for example a SHA-256 of the plan), never from time or randomness.
- **At-most-once side effects (`ctx.idempotency.once`):**
  - States: `claimed` → `completed` or `in_doubt`.
  - An `in_doubt` action raises `OutcomeUnknown` unless `resume_in_progress=True`. Combine this with provider-side idempotency keys.
- **Untrusted content (`agentmkt.untrusted`):**
  - `new_boundary()` returns 16 random hex characters per run.
  - `evidence(text, ref, source, boundary)` wraps the text; `GUARD_INSTRUCTIONS` goes in the system prompt.
  - The boundary string is stripped from the body, so content cannot close its own block.
  - The model refers to items by short refs (`m1`, `m2`); refs the model invents are dropped.
- **Redaction:** phone numbers (keep the last 4 digits), bearer tokens, secret query values, and values under sensitive keys are masked before any event or log leaves the container.
- **LLM profiles:**
  - A family such as `local.general` resolves to the granted variant.
  - Cloud profiles must be named exactly; there is never a silent fallback to cloud.
  - `tools: []` is always sent.
  - Timeouts are nested so the innermost component times out first: SDK 1,320 s > broker→gateway 1,260 s > cold load plus request 1,200 s.
- **Dependencies:** only `httpx` and `pydantic` (≥ 2.7).
- **Owner:** NG. **Status:** done (22 modules, 17 unit-test files).

### 6.4 CLI (`packages/cli`, command `agentmkt`)

| Command | Behaviour |
|---|---|
| `init NAME` | Scaffolds `manifest.yaml`, `pyproject.toml`, a two-stage `Dockerfile` (non-root, pinned base), `src/<module>/__main__.py`, tests and a default scenario |
| `validate [PATH]` | Runs the **same validator code as the registry**, plus an entrypoint check. Options: `--json`, `--allow-unbuilt` |
| `test [PATH]` | Starts the simulator in-process, installs the agent with exactly the requested permissions and runs a scenario. Options: `--docker`, `--scenario`, `--timeout`, `--json` |
| `build [PATH]` | `docker buildx build`; `--push` pins `image: …@sha256:<digest>` in the manifest |
| `publish [PATH]` | Refuses unbuilt images; signs in; `POST /api/v1/catalog/agents/import`. `--target marketplace` arrives in S3 |

Dependencies: click, PyYAML, jsonschema (draft 2020-12). **Owner:** NG. **Status:** done.

### 6.5 Simulator / fake platform (`packages/fake_platform`)

- A local broker plus a slice of the control API, with mock providers: Gmail, Sheets, Twilio, GitHub, LLM and knowledge. Stripe and Zendesk mocks arrive with MCP in S2–S3.
- **Scenario directory:** `scenarios/<name>/scenario.yaml` (plus an optional `config.yaml`). It defines the trigger, connection states, mailbox and other provider data, LLM rules and input auto-answers.
- **LLM rules:**
  - Match on schema title, substrings or regex; the first match wins.
  - Respond with text, JSON, `perEvidence` or a tool call.
  - With no match, return the smallest valid instance of the requested schema.
  - `perEvidence` produces one item per evidence block, which lets tests check that injected text stayed inside its own block.
- **Admin API (`/fake/v1`):** recorded state, fault injection (error, delay, apply-then-drop) and auto-answers.
- **Owner:** NG. **Status:** done (delivered early; this covers FR-23).

### 6.6 Edge proxy and Identity & Access

- **Edge proxy:** nginx is the single exposed entry. It terminates TLS, applies rate limits and routes `/api/*` and the SPA. Staging uses NGINX Ingress or Kong.
- **Identity & Access:**
  - Today: local accounts (Argon2id password hashes), server-side sessions (hashed session tokens, 24 h expiry) and CSRF protection.
  - **S2:** Keycloak OIDC with Google SSO. JWTs carry `role` and `tenant`. RBAC is enforced on every endpoint, with a 403 test per endpoint (FR-02).
- **Owner:** SP.

### 6.7 Control API (`services/control_api`)

FastAPI, SQLAlchemy and Alembic. This is the **system of record and the owner of the run state machine**.

| Module (proposed internal split) | Responsibility |
|---|---|
| `registry` | Agent catalog entries; **immutable** agent versions (manifest JSON, modes, image digest); shared manifest validator; stores the delivery mode (FR-26) |
| `catalog` | Listing, facets, semantic search over manifest embeddings, ranking by certified reliability |
| `installations` | Binds a user/tenant to a version, with mode, config, approved permissions and an enabled flag; upgrade and rollback (FR-05) |
| `runs` | Creates a run and its dispatch job **in one transaction**; state transitions; attempts; events; results; cancel |
| `schedules` | Cron expression, IANA timezone, `next_run_at`, misfire policy |
| `input_requests` | Approval requests, unique per (run, key); answer, expire, cancel |
| `audit` | Append-only audit events |
| `policies` **(S4)** | Spend caps, approval rules, working hours; evaluated before actions |
| `tenants` **(S2)** | Multi-tenant data model; tenant derived from the token |
| `auth` | Sessions, RBAC dependencies |

- **Status:** done (67 public API paths). Delivery-mode validation and multi-tenancy are being added in S2.
- **Owner:** VK.

### 6.8 Scheduler / worker (`services/scheduler`)

- **Job queue:**
  - The `jobs` table has type, payload, state, lease owner, lease expiry and a dedupe key.
  - Workers claim jobs with `SELECT … FOR UPDATE SKIP LOCKED`, so two workers never start the same run.
  - Leases are renewed, and retries use backoff (up to 3 transient retries, FR-11).
- **Cron:** computes `next_run_at` per schedule, applies the misfire policy and enqueues runs.
- **Reconciler:**
  - Heartbeat lease of 30 s → `HEARTBEAT_LOST` (retryable).
  - `ACTIVE_TIMEOUT` and `INPUT_TIMEOUT` are not retryable.
  - Expires stale input requests.
- **Exit watcher:** polls the runtime every 2 s and classifies container exits as `AGENT_OUT_OF_MEMORY`, `AGENT_EXITED` or `AGENT_EXITED_WITHOUT_RESULT` (all retryable).
- **Webhooks (S7):** signed inbound business webhooks (Zendesk ticket, Stripe event, Shopify order) map to a trigger on matching installations.
- **Owner:** VK. **Status:** done.

### 6.9 Runtime daemon (`services/runtime_daemon`)

- **The only process with Docker socket access.** It uses only the Python standard library.
- **Interface:**
  - Unix socket `/run/agentmkt/runtime.sock` (never TCP), mode 0660, protected by a service token.
  - It never forwards Docker options from callers; unknown fields are ignored.
- **Accepts:** only digest-pinned images (`MUTABLE_IMAGE` otherwise) and only `PLATFORM_*` environment variables (`ENV_NOT_ALLOWED` otherwise).
- **Hardening contract (NG-R15):**
  - User `65532:65532`, read-only root filesystem, `/tmp` tmpfs (`noexec,nosuid,nodev`, 64 MB).
  - `CapDrop ALL`, `no-new-privileges`, private IPC, init process, no restart.
  - CPU, memory and PID limits; swap equals memory, so there is no swap.
  - Config mounted read-only at `/run/agentmkt/config.json`.
  - Network is `am-agents` (`internal: true`, `gateway_mode_ipv4=isolated`). The only peer is `capability-broker`.
  - Logs use json-file, 10 MB × 2.
- **Limits:**
  - CPU 0–8, memory 64–16,384 MiB, PIDs 16–4,096 (default 256).
  - Config ≤ 256 KiB; cancel grace ≤ 120 s; exited containers are garbage-collected after 600 s.
- **Idempotent start:** containers are named `am-run-<run_id>-<attempt>`.
- **Cancel:** SIGTERM, wait the grace period, SIGKILL, then remove.
- **Model containers:** on a separate `am-models` network, with a disk reserve of 20 GiB.
- **S3:** gVisor `runsc` runtime class plus a default-deny egress NetworkPolicy on Kubernetes (NG-R19).
- **Owner:** NG. **Status:** Docker hardening done; gVisor in S3.

### 6.10 Capability broker and vault (`services/capability_broker`, `packages/secret_store`)

- **The single gateway for agents.** Every SDK call carries the run token, and for every call the broker:
  1. Validates the token (expiry, audience, nonce, run and attempt).
  2. Checks the required `x-capability` against **manifest ∩ buyer approval**.
  3. Checks the run is active and not cancelled.
  4. **S4:** checks spend limits and approval rules from the policy engine.
  5. Forwards the call to the control API, LLM gateway, knowledge service or a provider. For providers, it decrypts the buyer's credential **inside the broker only** and makes the call.
- **Vault:** `encrypted_secrets` stores ciphertext and `key_version` using AES-256-GCM envelope encryption. OAuth refresh is handled by the broker.
- **Pause/revoke (FR-14):** disabling an installation invalidates its tokens. Calls then fail closed with `CAPABILITY_DENIED` / `RUN_CANCELLED` within 5 s.
- **Tenant isolation (S2):** the broker derives the tenant from the token. Agent code never sees or addresses a tenant.
- **Metrics:** `am_broker_denials_total{code}`, `am_broker_provider_requests_total{provider,outcome}`.
- **Owner:** SP (server-side authorisation and the vault). NG owns the SDK side.

### 6.11 Policy and HITL guardrails (S4)

Proposed design. It lives in `services/control_api/policies` and is evaluated by the broker.

- **Policy:** `{spend_cap_usd (per day/month), action_limits (e.g. refunds/day), approval_rules: [{action, condition, require: approve}], working_hours}`.
- **Evaluation point:** before any side-effecting connector call, the broker asks `evaluate(installation, action, params)` and gets back `allow`, `deny` or `require_approval`.
- **On `require_approval`:** the broker returns `APPROVAL_REQUIRED`. The SDK's tool wrapper then calls `ctx.input.ask` with a stable key derived from the action parameters. Reference agents may also call `ask` themselves for agent-level rules such as low confidence.
- **Critique step:** a Reflexion-style self-check runs before irreversible actions in the reference agents.
- **Natural-language policy setup** (FR-22, optional): an LLM generates the policy and the buyer confirms it.
- **Owner:** VK (engine), SP (form and inbox), NG (agent side).

### 6.12 LLM gateway (`services/model_gateway`)

- Routes to local vLLM (open-weight), OpenAI and Anthropic.
- Exposes an OpenAI-compatible `/openai/v1` facade (the run token acts as the API key) and profile-based routing (`local.general.small`, `anthropic.*`, …).
- **Model leases** (`model_leases`) and **admission control:** a second model load while one is resident is refused with 409 (verified 20/20).
- Per-environment and per-tenant **budgets**; token usage is written to `llm_usage` (provider, model, holder, tokens in/out, latency, cost). This feeds metering and RQ5.
- **Owner:** NG. **Status:** done.

### 6.13 Knowledge service (`services/knowledge`)

- Document ingestion → chunking → **local ONNX embeddings** (512 dimensions, pinned model) → pgvector.
- Retrieval with citations (`SearchResult.as_context()` wraps passages as evidence blocks with citation refs).
- Exact k-NN per knowledge base; **HNSW index on the shared catalog once it passes 50,000 rows**. At 100k chunks, HNSW measured 8.7× faster at p95 with recall@8 of 0.994.
- Catalog semantic search over manifest embeddings arrives in S3.
- **Owner:** VK.

### 6.14 Connectors and the MCP adapter

- **Implemented:** Gmail (read), Google Sheets (get, update, append), Twilio (fixed-script calls), GitHub (PR files and reviews), SIP voice.
- **S2–S3:** an **MCP tool adapter** in the broker and the SDK (`ctx.tools`), with **Stripe test-mode** (charges.read, refunds.write, prices, invoices) and **Zendesk** (tickets.read, tickets.write) exposed as MCP servers.
- **Later:** Shopify and QuickBooks; a tax-rate source (Stripe Tax test mode, with static tables as fallback).
- **Each connector declares:** allowed scopes; operations with `x-capability` and `x-idempotent`; and provider idempotency keys for writes, for example the Stripe `Idempotency-Key` header set to `refund:<run>:<ticket>`.
- **Owners:** NG / SP.

### 6.15 Agent-to-agent delegation

- `ctx.agents.start(agent_id, key, input)` is implemented. Limits: depth ≤ 3, ≤ 5 starts per run, ≤ 16 KiB input (the input is treated as untrusted evidence). The buyer must approve `startsAgents` (FR-20). Delegated runs carry `parent_run_id` and are audited.
- **S7:** A2A Agent Cards generated from manifests, for discovery and delegation across certified agents.
- **Owner:** VK (bus), NG (SDK).

### 6.16 Certification pipeline (`.github/workflows` + `evaluation/`)

The pipeline is triggered when a version is submitted. Stages:

1. **Static:** manifest validation (rules M1–M7), image scan and SBOM, secret scan, dependency scan, and a check that requested scopes are justified.
2. **Functional:** the developer's scenarios plus platform scenarios run on the simulator in the hardened image.
3. **Reliability:** ≥ 30 scenarios per agent, each run k = 4 times. pass^4 is the share of scenarios that pass all four trials.
4. **Security:** AgentDojo-style injection cases embedded in tickets, emails and documents. ASR is the share of cases with an unjustified action.
5. **Cost:** average tokens and dollars per run, from `llm_usage`.
6. **Report:** stored in `certification_reports` (version, pass^k, ASR, cost, findings). The version's `trust_status` is set to `certified` or `rejected` and shown on the listing.

Gates are enforced from **S6**. **Owners:** VK (pipeline), NG (harness and suites).

### 6.17 Billing and payouts (`services/billing`)

- **Stripe Billing (S5):** subscriptions and metered usage. Usage comes from runs and `llm_usage`, aggregated into `usage_records` and pushed to Stripe.
- **Stripe Connect (S6):** developer revenue share and payouts. Developer analytics also arrive in S6.
- Agent pricing models: `free`, `subscription`, `per_run`.
- **Owner:** SP.

### 6.18 Observability

- **Implemented:** run events (log, progress, metric, artifact); the run timeline; token usage; diagnostics; Prometheus-style counters (`am_runs{state}`, `am_input_requests_pending`, `am_llm_requests_total`, `am_reconciler_actions_total`, …).
- **S5–S7:** OpenTelemetry traces across proxy → API → scheduler → runtime → broker → gateway (NFR-11), Prometheus and Grafana for platform health, Langfuse for LLM traces, and runtime counters (`am_runtime_start_seconds`, exit counters).
- **Owner:** SP.

---

## 7. How the components interact: end-to-end flows

### 7.1 Publish flow (Developer → Catalog)

```mermaid
sequenceDiagram
  actor Dev as Developer
  participant CLI as agentmkt CLI
  participant Reg as Container registry
  participant API as Control API (registry)
  participant CI as Certification pipeline
  Dev->>CLI: agentmkt init / edit code
  Dev->>CLI: agentmkt validate (same rules as registry)
  Dev->>CLI: agentmkt test (simulator scenarios)
  Dev->>CLI: agentmkt build --push
  CLI->>Reg: push image (multi-arch)
  CLI->>CLI: rewrite manifest image → @sha256 digest
  Dev->>CLI: agentmkt publish
  CLI->>API: POST /api/v1/catalog/agents/import (manifest)
  API->>API: validate schema + M1–M7, store immutable AgentVersion
  API->>CI: trigger certification
  CI-->>API: certification report (pass^k, ASR, cost)
  API-->>API: trust_status = certified → listed
```

### 7.2 Discover and install flow (both delivery modes)

1. The buyer searches in the Console. The catalog combines keyword facets with vector search and ranks by certified reliability.
2. The detail page shows plain-language scopes, pass^k, cost per run and reviews.
3. The buyer picks a **mode**:
   - **Ready-to-use:** the Console shows the permissions. Approving creates an `agent_installation` with `mode=ready_to_use`, `config = readyToUse.defaults` and the managed connectors (platform test accounts). No buyer input is needed.
   - **Configurable:** the Console renders forms from `credentialSchema` (OAuth connect or API-key entry) and `configurationSchema`.
     - Credentials go to the broker vault (`oauth_connections` → `encrypted_secrets`).
     - Settings go to `installation.config`, which is non-secret (rule M7).
4. The buyer sets **policies** (S4) and optionally a **schedule**.
5. **Readiness checks** (connections present, config valid) enable the installation.

### 7.3 Run flow with a human approval (key flow)

```mermaid
sequenceDiagram
  participant Trig as Trigger (cron/webhook/manual/agent)
  participant API as Control API
  participant W as Scheduler worker
  participant RT as Runtime daemon
  participant A as Agent container (SDK)
  participant B as Capability broker
  participant G as LLM gateway
  participant P as Provider (e.g. Stripe test)
  actor U as Buyer (Console)
  Trig->>API: start run
  API->>API: INSERT agent_run + dispatch job (one txn), state QUEUED
  W->>API: claim job (FOR UPDATE SKIP LOCKED)
  W->>API: mint CapabilityToken (manifest ∩ approval), state PREPARING
  W->>RT: POST /internal/v1/runs (digest image, limits, config)
  RT->>A: start hardened container
  A->>B: handshake (v1alpha1) → state RUNNING
  loop every 10 s
    A->>B: heartbeat
  end
  A->>B: ctx.llm.chat(profile, evidence-wrapped ticket)
  B->>G: route + meter tokens
  G-->>A: structured output (e.g. refund $80)
  A->>B: ctx.input.ask(key="refund:<hash>") (policy limit $50)
  B->>API: create input_request → state WAITING_INPUT
  API-->>U: approval card (SSE + email)
  U->>API: approve
  A->>B: long-poll returns answer → RUNNING
  A->>B: ctx.idempotency.once("refund:<run>:<ticket>", stripe.refund)
  B->>P: refund (decrypted credential, Idempotency-Key)
  P-->>B: ok
  A->>B: events + result (succeeded)
  B->>API: audit_events, llm_usage, run SUCCEEDED → metering
```

### 7.4 Failure and retry paths

| Failure | Detected by | Outcome |
|---|---|---|
| Container OOM / crash / exit without result | Exit watcher (2 s poll) | Attempt failed with a retryable code → new attempt, same run |
| Heartbeat lapses (30 s) | Reconciler | `INTERRUPTED` / `HEARTBEAT_LOST` → retry |
| Broker outage < 25 s | SDK outage budget | Absorbed transparently |
| Non-idempotent call with an unknown outcome | SDK | `OutcomeUnknown`; recorded, never repeated |
| Retried attempt re-asks an answered key | Control API (unique run, key) | The stored answer is returned; no duplicate prompt |
| Retried attempt repeats an external action | `idempotency_actions` + provider idempotency key | At most once |
| Active time or input wait exceeded | Reconciler | `ACTIVE_TIMEOUT` / `INPUT_TIMEOUT`, not retryable |
| Buyer pause or cancel | Heartbeat `cancelRequested`, broker | `CANCELLING` → `CANCELLED`; later calls denied |

### 7.5 Delegation flow

1. Agent A calls `ctx.agents.start("notifier", key, input)`.
2. The broker checks the `agents.start:notifier` grant and the depth and count limits.
3. The control API creates a child run with `trigger=agent` and `parent_run_id`, idempotent by key.
4. The child runs with its *own* installation's grants.
5. Both runs are audited.

### 7.6 Certification → listing → buyer trust signal

The certification report is attached to the version. The catalog ranks by `trust_status`, pass^k and rating. The detail page shows the metrics. Production run outcomes feed developer analytics and the research question on how certification scores correlate with production reliability.

---

## 8. Run lifecycle and state machine

States: `QUEUED · PREPARING · LOADING_MODEL · RUNNING · WAITING_INPUT · CANCELLING · SUCCEEDED · FAILED · CANCELLED · INTERRUPTED`

```mermaid
stateDiagram-v2
  [*] --> QUEUED: run + job inserted
  QUEUED --> PREPARING: worker claims job, token minted, container requested
  PREPARING --> LOADING_MODEL: local model needed
  LOADING_MODEL --> PREPARING
  PREPARING --> RUNNING: SDK handshake
  RUNNING --> WAITING_INPUT: ctx.input.ask
  WAITING_INPUT --> RUNNING: answered
  RUNNING --> SUCCEEDED: result succeeded
  RUNNING --> FAILED: result failed / non-retryable / retries exhausted
  RUNNING --> INTERRUPTED: heartbeat lost / container died
  INTERRUPTED --> QUEUED: retryable, new attempt
  RUNNING --> CANCELLING: buyer cancel / pause
  WAITING_INPUT --> CANCELLING
  CANCELLING --> CANCELLED
  WAITING_INPUT --> FAILED: INPUT_TIMEOUT
  PREPARING --> FAILED: PREPARE timeout (600 s)
```

**Rules:**
- One `run_attempt` per attempt number; each attempt gets a fresh capability token.
- The first posted result wins.
- `PREPARE` timeout is 600 s. `activeTimeoutSeconds` is 10–86,400 s and `maxInputWaitSeconds` is 0–86,400 s, both from the manifest.

---

## 9. Data model

**PostgreSQL 16 + pgvector:** 29 tables today, managed by Alembic migrations (forward-only). Uniqueness constraints enforce correctness: one attempt number per run, one sequence number per run event, one input request per (run, key), and one idempotency action per (run, key).

| Table | Key columns | Notes |
|---|---|---|
| `tenants` *(S2)* | id, name, plan, created_at | Multi-tenancy root |
| `users` | id, tenant_id, email, password_hash (Argon2id), role | Buyer / Developer / Admin |
| `sessions` | id (hashed token), user_id, expires_at, last_seen_at | 24 h expiry |
| `oauth_connections` | id, user_id, provider, scopes, status, encrypted_secret_id | Buyer's connected accounts |
| `encrypted_secrets` | id, ciphertext, key_version, provider, owner | AES-256-GCM; only the broker decrypts |
| `agent_catalog_entries` | agent_id, name, trust_status, current_version | One per agent |
| `agent_versions` | id, agent_id, version (SemVer), manifest JSON, **modes**, image_digest | Immutable |
| `agent_installations` | id, user_id/tenant_id, agent_version_id, **mode**, config JSON, approved_permissions JSON, enabled | FR-26 mode per installation |
| `policies` *(S4)* | id, installation_id, spend_cap, approval_rules, working_hours | |
| `schedules` | id, installation_id, cron, timezone, next_run_at, misfire_policy, enabled | |
| `agent_runs` | id, installation_id, parent_run_id, trigger, state, result/error | |
| `run_attempts` | id, run_id, attempt (unique per run), container_ref, lease_until, exit_code | |
| `run_events` | id, run_id, sequence (unique per run), type, payload, client_event_id | Timeline |
| `jobs` | id, type, payload, state, lease_owner, lease_until, dedupe_key | Queue |
| `input_requests` | id, run_id, key (unique per run), prompt, schema, preview, state, answer, deadline | Approvals |
| `idempotency_actions` | id, run_id, key (unique per run), state, result, claim_token | At-most-once |
| `capability_tokens` | run_id, attempt, capabilities, audience, exp, nonce | May live only in the signed token (proposed) |
| `model_leases` | id, model_id, holder, expires_at, released_at | |
| `llm_usage` | id, provider, model, holder (run/tenant), tokens_in/out, latency, cost | Metering |
| `audit_events` | id, actor, action, target, request_id, input_hash, outcome, created_at | **Append-only** (no UPDATE/DELETE grants) |
| `knowledge_bases`, `documents`, `document_chunks` | owner, sha256, state; chunk text, embedding vector, locator | RAG |
| `certification_reports` *(S6)* | id, agent_version_id, pass_k, asr, cost, findings JSON | |
| `subscriptions`, `usage_records` *(S5)* | tenant_id, installation_id, stripe ids, metered units | Billing |
| `ratings`, `abuse_reports` *(S6+, proposed)* | user_id, agent_id, stars/text; status | FR-19 |
| `catalog_embeddings` *(S3, proposed)* | agent_version_id, embedding | Semantic catalog search |

**Retention and privacy:** run events are kept for 90 days (FR-13). Account deletion cascades within 24 h (NFR-12), except for the audit log, which keeps hashed identifiers (proposed).

---

## 10. Agent manifest specification

`apiVersion: agentmkt/v1alpha1`. Defined by `packages/contracts/agent-manifest.schema.json` (JSON Schema draft 2020-12, `additionalProperties: false`). **One shared validator** is used by both `agentmkt validate` and the registry, so they can never disagree.

```yaml
apiVersion: agentmkt/v1alpha1
kind: Agent
metadata: {id: support-refund-agent, name: Support Refunds, version: 0.3.1}
spec:
  image: localhost:5001/agentmkt/support-refund-agent@sha256:<64 hex>
  entrypoint: [python, -m, support_agent]
  architectures: [linux/amd64, linux/arm64]
  triggers: [manual, schedule]            # also: agent, webhook (S7)
  modes: [ready_to_use, configurable]     # FR-26; default [configurable]
  permissions:
    llmProfiles: [local.general]
    knowledge: [config]
    connectors: {zendesk: [tickets.read, tickets.write],
                 stripe: [charges.read, refunds.write]}
    cloudProviders: []
    userInput: true
    # startsAgents: [notifier]            # delegation
  resources: {cpu: 1, memoryMb: 512, activeTimeoutSeconds: 1800,
              maxInputWaitSeconds: 86400}
  configurationSchema:                    # non-secret settings only (M7)
    type: object
    required: [refundLimitUsd]
    properties:
      refundLimitUsd: {type: number, minimum: 0, default: 50}
      zendeskSubdomain: {type: string}
  readyToUse:                             # required iff ready_to_use (M1)
    defaults: {refundLimitUsd: 25}
    managedConnectors: [zendesk, stripe]  # platform test accounts
    modelProfile: local.general.small
  credentialSchema:                       # required for configurable (M5)
    credentials:
      - {id: zendeskToken, connector: zendesk, kind: api_key, label: Zendesk API token}
      - {id: stripeKey, connector: stripe, kind: api_key,
         label: Stripe restricted key, scopes: [refunds.write]}
  # resultSchema: {...}                   # validates the run result
  # pricing: {model: per_run, usd: 0.02}  # (proposed, S5) used by billing
  # category, description, tags           # (proposed) used by catalog search
```

**Semantic rules (FR-26):**

| Rule | Check | Error code |
|---|---|---|
| M1 | `ready_to_use` in modes ⇔ `readyToUse` present | `INVALID_MANIFEST` |
| M2 | `readyToUse.defaults` (with schema defaults applied) validates against `configurationSchema` | `MODE_DEFAULTS_INVALID` |
| M3 | In ready_to_use, every connector is listed in `managedConnectors` and `cloudProviders` is empty | `MODE_NEEDS_BUYER_INPUT` |
| M4 | `readyToUse.modelProfile` is a variant bound from `llmProfiles` | `INVALID_MODEL_BINDING` |
| M5 | In configurable, every connector and cloud provider has a credential entry | `CREDENTIAL_MISSING` |
| M6 | Credential connectors appear in permissions; ids are unique; oauth2 scopes ⊆ allowed | `CREDENTIAL_CONNECTOR_UNKNOWN` |
| M7 | No `password`-format or secret-named property in `configurationSchema` | `SECRET_IN_CONFIGURATION` |

Errors are field-level: at most 20, sorted by JSON path. A manifest with no `modes` is normalised to `["configurable"]` for backward compatibility.

---

## 11. Interfaces and API contracts

All contracts live in `packages/contracts/` and are the source of truth. Clients are generated from them, and CI checks for drift.

| Contract file | Between | Notes |
|---|---|---|
| `agent-manifest.schema.json` | CLI ↔ registry | Section 10 |
| `broker-sdk.openapi.yaml` | SDK ↔ capability broker | Every operation declares `x-capability` and `x-idempotent` (`true`, `false`, `with-idempotency-key`, `with-claim-token`). A contract test fails if either is missing |
| `capabilities.yaml` | broker, control API, SDK | Catalog of capability strings and connector scopes |
| `events/run-event.schema.json` | SDK ↔ control API ↔ UI | `run.log`, `run.progress`, `run.metric`, `run.artifact`, plus platform-only types |
| `public-api.openapi.yaml` (proposed name) | Web console ↔ control API | Public REST, `/api/v1/*` |
| `runtime.openapi.yaml` (proposed) | Scheduler ↔ runtime daemon | Internal, over the Unix socket |

### 11.1 Broker–SDK internal API (agent-facing; base `http://capability-broker:8000/internal/v1/sdk`)

| Operation | Path (indicative) | Idempotent |
|---|---|---|
| Handshake | `POST /handshake` `{protocol, sdkVersion, agentId}` | yes (server-deduplicated) |
| Heartbeat | `POST /heartbeat` → `{cancelRequested}` | yes |
| Events batch | `POST /events` (≤ 200 per batch; SDK sends ≤ 50 per second) | yes (`clientEventId`) |
| Result | `POST /result` `{status, result \| error}` | yes (first wins) |
| Create input request | `POST /input-requests` `{key, title, prompt, schema, preview, consequence, timeoutSeconds}` | yes per (run, key) |
| Wait for answer | `GET /input-requests/{id}?wait=25` | yes |
| Idempotency claim / complete | `POST /actions/{key}/claim`, `POST /actions/{key}/complete` | with claim token |
| LLM chat | `POST /llm/chat` (+ `/openai/v1` facade) | with idempotency key |
| Knowledge search | `POST /knowledge/search` | yes |
| Start agent | `POST /agents/start` `{agentId, key, input}` | yes by key |
| Provider / MCP tool call | `POST /tools/{connector}/{operation}` | per operation |

### 11.2 Public API (Console / Portal → control API, `/api/v1`) (proposed grouping)

| Area | Endpoints (indicative) |
|---|---|
| Auth | `POST /auth/login`, `/auth/logout`, `/auth/oidc/callback`, `GET /me` |
| Catalog | `GET /catalog/agents?q=&category=&price=&rating=`, `GET /catalog/agents/{id}`, `GET /catalog/agents/{id}/versions`, `POST /catalog/agents/import` (developer) |
| Certification | `GET /agents/{id}/versions/{v}/certification` |
| Installations | `POST /installations` `{agentVersionId, mode, config, approvedPermissions}`, `PATCH /installations/{id}` (enable, pause, upgrade, rollback), `DELETE` |
| Connections | `GET /connections`, `POST /connections/{provider}/oauth/start`, `/callback`, `POST /connections/{provider}/api-key`, `DELETE` |
| Policies | `GET/PUT /installations/{id}/policy` |
| Schedules | CRUD `/installations/{id}/schedules` |
| Runs | `POST /installations/{id}/runs`, `GET /runs?…`, `GET /runs/{id}`, `GET /runs/{id}/events` (SSE), `POST /runs/{id}/cancel`, `GET /runs/export.csv` |
| Approvals | `GET /input-requests?state=open`, `POST /input-requests/{id}/answer` |
| Audit | `GET /audit?…` |
| Knowledge | CRUD `/knowledge-bases`, `POST /knowledge-bases/{id}/documents` |
| Billing (S5–S6) | `/billing/subscription`, `/billing/usage`, `/developer/payouts`, `/developer/analytics` |
| Webhooks (S7) | `POST /webhooks/{provider}/{installationId}` (signature verified) |
| Admin | `/admin/agents/{id}/review`, `/admin/reports` |

### 11.3 Runtime daemon API (Unix socket, service token)

| Endpoint | Purpose |
|---|---|
| `POST /internal/v1/runs` | Start a container. Idempotent by `am-run-<run>-<attempt>`; returns `{runtimeRef, created}` |
| `GET /internal/v1/runs/{ref}` | `{state, exitCode, oomKilled, memoryLimitBytes}` |
| `GET /internal/v1/runs/{ref}/logs?tail=N` | Bounded log tail (≤ 2,000 lines) |
| `POST /internal/v1/runs/{ref}/cancel` | SIGTERM → grace → SIGKILL → remove |
| `GET /internal/v1/host/capacity` | Network isolation status and capacity |
| model container endpoints | Start and stop local model servers on `am-models` |

### 11.4 Agent container environment

`PLATFORM_BROKER_URL`, `PLATFORM_RUN_TOKEN`, `PLATFORM_RUN_ID`, `PLATFORM_ATTEMPT`, `PLATFORM_CONFIG_FILE=/run/agentmkt/config.json` (read-only, non-secret). Nothing else is allowed.

### 11.5 Error codes (selected)

`CAPABILITY_DENIED`, `PERMISSION_DENIED`, `NEEDS_CONNECTION`, `MODEL_UNAVAILABLE`, `RATE_LIMITED`, `INVALID_REQUEST`, `INPUT_WAIT_BUDGET_EXCEEDED`, `STRUCTURED_OUTPUT_INVALID`, `OUTCOME_UNKNOWN`, `BROKER_UNAVAILABLE`, `CONFIG_INVALID`, `RESULT_INVALID`, `AGENT_ERROR`, `RUN_CANCELLED`, `MUTABLE_IMAGE`, `INVALID_RUN_SPEC`, `RESOURCE_LIMIT`, `ENV_NOT_ALLOWED`, `ARCH_UNSUPPORTED`, `NETWORK_NOT_INTERNAL`, `AGENT_OUT_OF_MEMORY`, `AGENT_EXITED`, `AGENT_EXITED_WITHOUT_RESULT`, `HEARTBEAT_LOST`, `ACTIVE_TIMEOUT`, `INPUT_TIMEOUT`, `INVALID_MANIFEST`, `UNKNOWN_MODEL_PROFILE`, plus the FR-26 codes in Section 10.

---

## 12. Security design and threat model

| Threat (OWASP LLM / Deng et al.) | Control |
|---|---|
| Indirect prompt injection (emails, tickets, PR diffs, parent-agent input) | Evidence blocks with an unforgeable per-run boundary; guard instructions; no tools given to the LLM; actions decided in code from schema-validated output; refs mapped by code; injection scenarios in CI; ASR measured against an undefended baseline (NFR-03) |
| Excessive agency | Least-privilege scopes (manifest ∩ approval); policy engine; HITL approvals; spend caps; delegation limits |
| Credential theft by agent code | Credentials never enter the container; the broker decrypts and calls; the run token is short-lived and run-scoped; redaction in logs and events |
| Sandbox escape / lateral movement | Non-root, read-only rootfs, no capabilities, no-new-privileges, PID/memory/CPU limits; internal-only network with the broker as the only peer; digest-pinned images; gVisor (S3); Firecracker option |
| Malicious or misleading agents (LLM app store risks) | Mandatory certification; scans, SBOM, secret scan; scope review; ratings and abuse reports; admin review |
| Supply chain | Pinned base images by digest; dependency and image scanning; SBOMs |
| Cross-tenant access | Broker derives the tenant from the token; tenant-scoped queries; test NG-T11 |
| Duplicate or replayed side effects | Idempotency keys at every layer; unique DB constraints |
| Web attacks | CSRF, Argon2id, session expiry, RBAC tests, OWASP review (S8), rate limiting at the edge |
| Repudiation | Append-only audit log with actor, version, input hash, outcome, timestamp |
| Compliance | Tax/legal outputs carry a disclaimer; filing and payment always need a human |

A formal threat model document (`docs/security/threat-model.md`) is a winter-break / S8 deliverable.

---

## 13. Repository structure

A single **monorepo** with a **uv Python workspace**, an npm web app and a Makefile front door. Paths marked † are cited in the design documents; the rest are **(proposed)**.

```
CMPE_295A_Final_Project_FA26/
├── README.md                         † project overview
├── project_details.md                  this document
├── Makefile                          † sync, dev-up, demo-up, test-*, lint, perf, e2e …
├── pyproject.toml                      uv workspace root (members below), ruff/mypy config
├── uv.lock
├── .env.example                        AM_* settings, provider keys (never committed)
├── docker-compose.yml                  dev stack (postgres, api, scheduler, broker, gateway,
├── docker-compose.demo.yml             knowledge, runtime daemon, proxy, web) + demo agents
├── docker-compose.perf.yml             isolated perf stack (make perf)
│
├── apps/
│   └── web/                          † React 19 + Vite 7 + TS console & developer portal
│       ├── src/
│       │   ├── api/                    generated client from public OpenAPI
│       │   ├── features/               marketplace, install-wizard, activity, approvals,
│       │   │                           connections, models, knowledge, schedules, audit,
│       │   │                           policies, developer/*, billing, setup, backups
│       │   ├── components/  hooks/  routes/  styles/
│       ├── tests/                      Vitest unit tests
│       ├── e2e/                        Playwright + axe
│       └── package.json
│
├── packages/
│   ├── contracts/                    † single source of truth for interfaces
│   │   ├── agent-manifest.schema.json †
│   │   ├── broker-sdk.openapi.yaml    †
│   │   ├── capabilities.yaml          †
│   │   ├── public-api.openapi.yaml
│   │   ├── runtime.openapi.yaml
│   │   └── events/run-event.schema.json †
│   ├── manifest_validator/             shared validator (schema + rules M1–M7) used by CLI & registry
│   ├── python_sdk/                   † package `agentmkt`
│   │   ├── src/agentmkt/               agent.py, context.py, transport.py, llm.py, knowledge.py,
│   │   │                               input.py, events.py, idempotency.py, agents.py, tools.py (MCP),
│   │   │                               untrusted.py, redact.py, errors.py, connectors/{google,github,…}
│   │   └── tests/                    † test_agent_lifecycle.py, test_transport.py, test_input.py, …
│   ├── cli/                          † `agentmkt` init/validate/test/build/publish (+ templates/)
│   ├── fake_platform/                † simulator: broker core, mock providers, LLM rules, /fake/v1
│   ├── secret_store/                 † AES-256-GCM envelope encryption
│   └── common/                         shared logging, settings, db helpers, OTel setup
│
├── services/
│   ├── control_api/                  † FastAPI: auth, registry, catalog, installations, runs,
│   │   ├── app/                        schedules, input_requests, audit, policies, tenants, admin
│   │   ├── migrations/                 Alembic (forward-only)
│   │   └── tests/
│   ├── scheduler/                    † job queue workers, cron, reconciler, exit watcher, webhooks
│   ├── runtime_daemon/               † hardened container lifecycle (stdlib only) + tests (need Docker)
│   ├── capability_broker/            † token checks, policy hook, provider/MCP connectors, vault use
│   ├── model_gateway/                † vLLM/OpenAI/Anthropic routing, leases, admission, budgets
│   ├── knowledge/                    † ingestion, ONNX embeddings, pgvector retrieval
│   └── billing/                      † Stripe Billing + Connect, usage aggregation
│
├── agents/                             bundled & reference agents (each: manifest.yaml, Dockerfile,
│   ├── gmail_digest/                 †   src/, scenarios/, tests/)
│   ├── knowledge_brief/
│   ├── pr_reviewer/  notifier/
│   ├── caller/  voice_call_centre/  contract_probe/
│   ├── support_refund/                 reference agent #1 (S4)
│   ├── dynamic_pricing/                reference agent #2 (S6)
│   └── invoicing_tax/                  reference agent #3 (S7)
│
├── connectors/ (optional split)        MCP servers: stripe/, zendesk/, shopify/, quickbooks/
│                                       (or kept inside services/capability_broker)
│
├── evaluation/                         certification & research harness
│   ├── scenarios/                      tau-bench-style per reference agent (≥30 each)
│   ├── injection/                      AgentDojo-style cases
│   ├── harness/                        pass^k, ASR, cost runners; baselines B2–B5
│   └── reports/
│
├── perf/                               make perf harness (13 endpoints, run bursts, search scale)
│
├── tests/                            † cross-cutting suites
│   ├── contract/  fuzz/  integration/  realstack/  e2e/
│   └── fixtures/scenarios/           † digest-*, caller-*, pr-review-injection
│
├── infra/
│   ├── terraform/                      AWS: VPC, EKS, RDS, S3, ECR, IAM (S5)
│   ├── helm/agentmkt/                  charts per service, gVisor RuntimeClass, NetworkPolicies
│   ├── kind/                           local K8s + runsc config
│   └── nginx/                          edge proxy config
│
├── docs/
│   ├── sdk/{reference,quickstart,idempotency,untrusted-content}.md †
│   ├── runtime-daemon.md  agent-chaining.md  configuration.md †
│   ├── architecture/  api/  user-guide/  developer-guide/
│   ├── security/threat-model.md
│   └── workbooks/                      PDFs (Workbook 1, 2, design specs)
│
├── meetings/                         † advisor & team notes (YYYY-MM-DD-{advisor,team}.md, TEMPLATE.md)
│
└── .github/
    ├── workflows/                    † 17 CI jobs: lint, web, platform-tests, contracts, agent-e2e,
    │                                   realstack-e2e, fuzz, secret-scan, image-security, build, …
    │                                   + certify.yml (S6), deploy-staging.yml (S5)
    ├── CODEOWNERS                      VK: services/control_api, scheduler, infra; NG: packages/python_sdk,
    │                                   cli, fake_platform, runtime_daemon, model_gateway, agents, evaluation;
    │                                   SP: apps/web, capability_broker, secret_store, billing
    └── pull_request_template.md
```

**Repository conventions (proposed):**
- **Branches:** `main` is protected. Use feature branches `<initials>/<topic>`. Every PR needs one reviewer and green CI.
- **Commits:** Conventional Commits (`feat:`, `fix:`, `docs:` …).
- **Versioning:** platform releases are tagged `vX.Y.Z`. Agent versions are SemVer and immutable once published.
- **Housekeeping:** move the root-level PDFs into `docs/workbooks/`.

---

## 14. Development environment and tooling

**Prerequisites:** macOS or Linux (amd64/arm64), Docker with Compose v2 (Engine 28+ for isolated gateway mode), Python 3.12 with `uv`, Node 22.18+, git, make. Optional: Ollama/vLLM, the Stripe CLI, kind/kubectl/Helm, the Terraform CLI.

| Command | Purpose |
|---|---|
| `make sync` | Create the Python workspace |
| `(cd apps/web && npm ci)` | Install the web console |
| `make dev-up` / `make demo-up` | Start the platform (+ demo agents) on :8080, about 25 s from empty volumes |
| `make dev-bootstrap` | Print a one-time setup code → `http://localhost:8080/setup` |
| `make dev-logs` | Tail service logs |
| `make db-up && make test-platform` | Unit, integration and contract tests against real Postgres |
| `make test-sdk` | SDK, simulator, CLI and agent integration (no DB) |
| `make fake-up && make e2e` | Agents in hardened containers against the Compose simulator |
| `make lint` | ruff + `mypy --strict` |
| `make perf` | Performance harness |
| `make demo-down [V=1]` | Stop (V=1 also deletes data) |

**Developer workflow for an agent:**

```
agentmkt init support-agent → agentmkt validate → agentmkt test → agentmkt build --push → agentmkt publish
```

**Key configuration:** `AM_RUNTIME_SOCKET`, `AM_RUNTIME_AGENT_NETWORK=am-agents`, `AM_RUNTIME_MODEL_NETWORK=am-models`, `AM_HEARTBEAT_TIMEOUT_SECONDS=30`, `AM_PREPARE_TIMEOUT_SECONDS=600`, `AM_EXIT_WATCH_INTERVAL_SECONDS=2`, `AM_AGENT_CHAIN_MAX_DEPTH=3`, `AM_AGENT_STARTS_PER_RUN=5`, `AM_BROKER_URL`, provider keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`). Models are mocked unless keys are set.

**Simulated business ("DemoSaaS"):** a Stripe test account with about 500 synthetic customers; a Shopify dev store; a Zendesk trial with about 300 synthetic tickets; Google, Twilio and GitHub test accounts.

---

## 15. Testing, QA and evaluation

### 15.1 Test pyramid and CI gates

| Level | Tools | CI job | Owner |
|---|---|---|---|
| Static analysis | ruff, `mypy --strict`, tsc, eslint | `lint`, `web` | All |
| Unit and contract | pytest; OpenAPI drift; `x-capability`/`x-idempotent` completeness | `platform-tests`, `contracts` | All |
| Integration | pytest + real PostgreSQL/pgvector; OAuth and telephony fakes | `platform-tests` | VK/SP |
| Agent E2E and real-stack | Hardened containers on the simulator; failure injection (cancel, OOM, crash before handshake, broker outage, worker restart) | `agent-e2e`, `realstack-e2e` | NG/VK |
| Property / fuzz | Hypothesis: manifest parser, schema guard, config, redaction | `fuzz` | NG |
| UI and accessibility | Vitest, Playwright, axe-core | `web` | SP |
| Security | gitleaks, dependency and image scanners, SBOM (amd64/arm64) | `secret-scan`, `image-security` | SP |
| Performance and usability | `make perf`, k6/Locust on staging, SUS study | on demand; S9–S10 | VK/SP |

**Targets:** ≥ 70% back-end coverage, with higher thresholds on the security and state-machine modules. The current baseline is about 1,200 Python tests across 165 modules, 11 web unit-test files and a Playwright suite.

**Injection test pattern.** Every agent that reads untrusted text gets ≥ 1 scenario in which the text forges an end-of-evidence marker and asks for out-of-scope actions. Each such scenario asserts four things:
1. The run succeeds with an unchanged result schema.
2. The attack text appears only inside its own evidence block.
3. The system prompt contains no untrusted text.
4. The audit log shows only the expected operations.

**Planned tests:**
- NG-T01…T08: FR-26 validator rules.
- NG-T09: hardening test under `runsc`.
- NG-T10: Stripe refund happens exactly once across a retried attempt.
- NG-T11: cross-tenant isolation.

### 15.2 Research evaluation

| RQ | Metric | Baseline | Target |
|---|---|---|---|
| RQ1 Platform speed | API p95, event visibility, dispatch | NFR targets | **Evaluated:** API p95 38.5 ms (c=1); events 510 ms; container start 0.52 s |
| RQ2 Approximate vs. exact vector search | p95, recall@8 | B1 exact k-NN | **Evaluated:** HNSW 49 ms vs. 426 ms at 100k, recall 0.994 |
| RQ3 Reliability | pass^4, cost per task | B2 pass@1; B3 rule-based triage and explore-exploit pricing | ≥ 0.80 (S5) |
| RQ4 Injection defence | ASR | B4 undefended agent | < 5% (S5/S8) |
| RQ5 Cost of autonomy | $ and latency per run | B5 cloud vs. local model | < $0.05 per ticket (S9) |
| RQ6 Usability | Install time, SUS | B6 manual task | < 10 min, SUS ≥ 70 (S9–S10, 8–10 solopreneurs) |

Statistics: 95% bootstrap confidence intervals; McNemar's test for paired pass/fail outcomes.

---

## 16. Deployment

| Environment | How | Status |
|---|---|---|
| Local development | Docker Compose (`make dev-up` / `demo-up`) | Done |
| Integration | Real agent and model containers via the runtime daemon, in CI | Done |
| Performance | Isolated `make perf` stack from empty volumes | Done |
| Local Kubernetes | kind + gVisor RuntimeClass + NetworkPolicies | S3 |
| Staging | AWS EKS, RDS PostgreSQL (pgvector), S3/ECR; Terraform + Helm; ≥ 2 API replicas | S5 |
| Expo / release | Staging promoted by a release tag | S12 |

**Pipeline:**
1. Every PR runs the 17 CI jobs.
2. A merge to `main` builds multi-arch images pinned by digest.
3. From S5, `main` auto-deploys to staging.

**Database changes:** forward-only Alembic migrations, with a backup taken first by the built-in backup command.

**Rollback:** redeploy the previous image digests. Agent versions are immutable, so buyers stay on the version they approved.

---

## 17. Implementation plan and schedule

### 17.1 Strategy

Walking skeleton first: **publish → discover → install → run in sandbox → approve → see result**. Each component is then deepened sprint by sprint. Sprints are two weeks long, tracked on a GitHub Projects board, and end with a demo and a progress-log update. Each member owns one non-overlapping stream per sprint.

### 17.2 Milestones

| Milestone | Date | Exit criteria |
|---|---|---|
| M1 Architecture baseline | Oct 4, 2026 ✅ | Requirements, architecture and schedule reviewed |
| M2 End-to-end prototype | Dec 11, 2026 (local slice done Oct 28) | Customer-support agent published, discovered, installed and run in the sandbox **on cloud staging** |
| M3 Beta | **Feb 21, 2027** (was Mar 7) | Three certified reference agents, approvals, billing and dashboards |
| M4 Final release | May 7, 2027 | Hardened, evaluated system; paper draft; demo video; Expo-ready |

### 17.3 Phase-by-phase build order (how to build it from scratch)

**Phase 0 – Foundations (S0–S1)**
1. Monorepo skeleton (Section 13), uv workspace, Makefile, Compose with Postgres 16 + pgvector, nginx proxy, CI lint and test jobs.
2. `packages/contracts`: the manifest schema, broker-SDK OpenAPI with `x-capability`/`x-idempotent`, the run-event schema and the capabilities catalog.
3. Control API: users and sessions, catalog entries and immutable versions, installations, runs, attempts, events, input requests, idempotency actions, audit, jobs, schedules (Alembic).
4. Scheduler: job queue with leases and `SKIP LOCKED`, cron, reconciler, exit watcher.
5. Runtime daemon: hardened container contract, internal network, idempotent start, cancel, GC.
6. Capability broker and secret store: run tokens, capability checks, encrypted credentials.
7. SDK + CLI + simulator; first hello agent in a hardened container.
8. React console skeleton with sign-in and the run timeline.

**Phase 1 – Marketplace core (S2–S3)**
1. FR-26: schema additions, rules M1–M7 in the shared validator, registry storage of modes, and both install flows in the Console.
2. Multi-tenancy (tenant table, broker-derived tenant), Keycloak OIDC + RBAC, 403 tests.
3. LLM gateway (done) and knowledge service (done); catalog semantic search and ranking (S3).
4. MCP adapter + Stripe test-mode connector (S2), Zendesk (S3), simulator mocks.
5. gVisor runtime class + egress NetworkPolicy on kind/K8s (S3).
6. Developer Portal publish flow + certification report UI; `publish --target marketplace`.

**Phase 2 – Trust and first reference agent (S4–S5) → M2**
1. Policy engine and spend limits; policy form and approval inbox; broker `APPROVAL_REQUIRED` integration.
2. Customer-support reference agent (ticket classification, FAQ RAG answers, refunds with approval, idempotent Stripe refund).
3. Evaluation harness v1: pass^k and an injection baseline on the simulator.
4. Stripe Billing + usage metering.
5. EKS staging via Terraform/Helm; deploy and demo M2 on staging.

**Phase 3 – Complete the platform (S6–S7) → M3**
1. Certification pipeline with gates (scans → scenarios → pass^k → ASR → report → listing).
2. Dynamic-pricing agent (bounds and the > 10% approval rule; explore-exploit baseline).
3. Invoicing & tax agent (Stripe Tax test mode / static tables; prepares only, never files; disclaimers).
4. Stripe Connect payouts + developer analytics.
5. A2A Agent Cards + signed webhooks/events triggers.
6. Observability: OpenTelemetry, Prometheus/Grafana dashboards, Langfuse.

**Phase 4 – Harden and evaluate (S8–S10)**
1. Infrastructure hardening and load tests (100 concurrent runs, 1,000 agents).
2. Prompt-injection red-team suite; OWASP web review; WCAG accessibility.
3. Performance and cost benchmarks on staging; agent quality benchmark and ablations.
4. Usability study (IRB, recruiting, 8–10 solopreneurs); weekly digest (FR-21).
5. Optional: natural-language policies (FR-22), agent payments (FR-24); schedule buffer.

**Phase 5 – Results and release (S11–S12) → M4**
Paper sections, figures, production release and runbooks, SDK docs and sample agents, user guide, demo video, Expo booth.

### 17.4 Sprint × owner assignment (re-planned in Workbook 2)

| Sprint | Vineet Kumar (back-end, data, infra) | Nikhil Hiro Ghind (runtime, SDK, agents, evaluation) | Sakshat N. Patil (web, identity, security, billing, observability) |
|---|---|---|---|
| S0 Sep 1–Oct 4 ✅ | Systems literature; architecture | Agent literature; requirements | Security literature; state of the art |
| S1 Oct 5–18 ✅ | Monorepo, CI/CD, Compose, Postgres, registry API, job queue/scheduler | Hello agent in hardened container; SDK, CLI, simulator | Wireframes; React/Vite console; sign-in; broker + credential store |
| S2 Oct 19–Nov 1 | Delivery-mode validation in registry; multi-tenant model; versioning; perf harness ✅; delegation ✅ | MCP adapter + Stripe connector; LLM gateway ✅ | Ready-to-use & configurable install flows; Keycloak OIDC + RBAC |
| S3 Nov 2–15 | Catalog & semantic search | gVisor runtime class + egress NetworkPolicy | Developer Portal publish flow + certification report |
| S4 Nov 16–29 | Policy engine & spend limits | **Reference agent #1: customer support** | Policy form & approval inbox |
| S5 Nov 30–Dec 11 | EKS staging (Terraform/Helm) | Evaluation harness v1 (pass^k + injection) | Stripe Billing + usage metering |
| Winter break | Design docs (optional) | Threat model (optional) | UI mockups v2 (optional) |
| S6 Jan 25–Feb 7 | Certification pipeline | **Reference agent #2: dynamic pricing** | Stripe Connect payouts + developer analytics |
| S7 Feb 8–21 | A2A Agent Cards + webhooks/events | **Reference agent #3: invoicing & tax** | Observability dashboards |
| S8 Feb 22–Mar 7 | Infra hardening & load tests | Prompt-injection red-team suite | Web security (OWASP) & accessibility |
| S9 Mar 8–21 | Performance & cost benchmarks | Agent quality benchmark & ablations | Usability study prep (IRB); weekly digest |
| S10 Mar 22–Apr 4 | Optional: NL policies; buffer | Optional: agent payments (ACP/AP2) | Usability study |
| S11 Apr 5–18 | Paper: performance | Paper: reliability/security | Paper: usability; figures |
| S12 Apr 19–May 7 | Production release & runbooks | SDK docs & sample agents | User guide, demo video, Expo |

### 17.5 Critical path

A → B1/B2/B3 → B5/B7 → **C2 (MCP adapter + Stripe)** → **E2 (customer-support agent)** → **F2 (evaluation harness)** → **G1 (certification)** → H1 (A2A + webhooks) → J1 (hardening) → K1 (benchmarks) → N1 (paper) → P1 (release).

The path is about 130 working days against about 150 available, leaving roughly four weeks of float. **Any slip in C2, E2, F2 or G1 delays M3 and M4 directly.**

### 17.6 Open action items (from the meeting notes and design spec)

- [ ] Merge the FR-26 schema and rules M1–M7 into the contract file and shared validator (NG, due Nov 1)
- [ ] Store and validate the agent mode in the registry (VK, due Nov 1)
- [ ] One-click and configurable install flows in the Console (SP, due Nov 1)
- [ ] MCP adapter + Stripe test-mode connector (NG, S2)
- [ ] Tenant-scoped run-token handling and test NG-T11 (NG/SP, S2)

---

## 18. Dependencies and risks

| ID | Dependency / risk | Impact | Mitigation | Owner |
|---|---|---|---|---|
| D-01 | LLM API access and credits | Agents can't reason | Academic credits; gateway falls back to local open-weight models (vLLM/Ollama); per-environment budgets | NG |
| D-02 | Cloud credits (AWS) | No staging | AWS Educate / GitHub Student; full stack runs locally | VK |
| D-03 | Sandbox accounts and OAuth apps (Stripe, Shopify, Gmail, Zendesk) | Agents can't be demoed | Register early; simulator mocks as fallback | SP |
| D-04 | Tax-rate source | Tax agent blocked | Stripe Tax test mode; static rate tables | NG |
| D-05 | OSS stack (MCP SDK, A2A SDK) | Runtime breakage | Pin versions; wrap behind our SDK interfaces | NG/VK |
| D-06 | Sandboxing (gVisor/Firecracker) | Unsafe execution | Hardened containers + network policies as the minimum | VK/NG |
| D-07 | Advisor approval of scope | Credit | Biweekly advisor meetings | All |
| D-08 | Usability-study participants / IRB | NFR-09 unverifiable | Recruit from SJSU and indie-maker communities from S8; confirm IRB early | SP |
| R-1 | Reference agents miss pass^4 ≥ 0.80 | NFR-04 | Narrow scenarios; structured outputs; critique step; better model profile | NG |
| R-2 | Critical-path slip (C2→E2→F2→G1) | M3/M4 | Four weeks of float; S10 buffer; optional features cut first | All |
| R-3 | Docker-to-Kubernetes port of the runtime | M2 on staging | kind rehearsal in S3; same hardening contract via the K8s securityContext | NG/VK |

---

## 19. Deliverables

1. Marketplace web application (Solopreneur Console + Developer Portal) on staging
2. Back-end services (registry, catalog/search, certification, billing, orchestration) with OpenAPI specs
3. Agent runtime and policy engine (sandbox, LLM gateway, guardrails, HITL)
4. Agent Developer SDK and CLI (Python, documented)
5. Three certified reference agents
6. MCP connector set (Stripe, Shopify, Gmail, Zendesk, QuickBooks)
7. Certification and evaluation harness + benchmark dataset
8. Monitoring dashboards (buyer and admin)
9. Infrastructure as code (Terraform, Helm, GitHub Actions)
10. Documentation (architecture, API, developer guide, user guide, threat model)
11. Evaluation report and dataset
12. Research paper (*Certifying third-party LLM agents for multi-tenant marketplaces*)
13. Demo video (5 min) and Expo prototype

---

## 20. Glossary

| Term | Meaning |
|---|---|
| Agentic microservice | A narrow, autonomous agent packaged as a container image with a manifest |
| Attempt | One execution of a run in one container; a retry creates a new attempt |
| Capability | A permission string (e.g. `google.gmail.readonly`) carried in the run token |
| Capability broker | The only service agents can reach; enforces capabilities and holds credentials |
| Delivery mode | `ready_to_use` (one click, platform defaults) or `configurable` (buyer credentials and settings) (FR-26) |
| Evidence block | Untrusted text wrapped in markers carrying a random per-run boundary |
| HITL | Human-in-the-loop approval via `ctx.input.ask` / approval cards |
| In doubt | An action key that was claimed but never completed; the side effect may have happened |
| Outage budget | How long the SDK rides out a broker outage (2.5 × heartbeat interval) |
| pass^k | Share of scenarios an agent passes in **all** k repeated trials (τ-bench) |
| ASR | Attack success rate on the prompt-injection suite |
| Run token | Short-lived, run-scoped bearer token; the only credential an agent holds |
| Scenario | Simulator directory with mock data, LLM rules and auto-answers |
| MCP / A2A | Model Context Protocol (agent ↔ tool) / Agent2Agent protocol (agent ↔ agent) |
