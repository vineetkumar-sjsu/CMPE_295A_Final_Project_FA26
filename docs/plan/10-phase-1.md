# Phase 1: Walking Skeleton (milestone M2)

## 1. Goal and demo deliverable

Build the thinnest complete path through the system: **publish → build → discover → install (both modes) → run in a hardened container → watch live → approve → see the effect → cancel / survive a crash**.

**The deliverable** is a stack that starts with `make reset && make up && make seed` on a laptop and runs the [demo script (§6)](#6-demo-script-p1), using the real Anthropic model. The same script must also pass automatically with the mock LLM (`make demo-p1-check`, in CI).

**Not in Phase 1:** Stripe, the vault and connections, policies, knowledge, schedules, webhooks, certification, semantic search, billing, Google login, per-run networks, gVisor.

## 2. Order of work

There is no day-by-day schedule. Work runs in this order, and each checkpoint is a gate that must pass before the next stage is considered done.

1. **Bootstrap:** P1-VK-01. The repository scaffold already exists (§4.1 lists what remains).
2. **Contracts:** P1-VK-00, P1-SP-00 and P1-NG-00, merged before any component work. Then **CP1**.
3. **Components** built against test doubles. Then **CP2**.
4. **UI flows** and the support-triage agent. Then **CP3**.
5. `demo-p1-check` green in CI, plus one live rehearsal with the real LLM. Then the demo.

**Integration checkpoints:**
- **CP1 (contracts frozen):**
  - `make up` starts postgres, control-api, worker, broker, runtime, llm-gateway, demo-saas, web, proxy, registry and mailpit.
  - Every `/healthz` returns 200.
  - `make contracts-check` passes.
- **CP2 (echo end to end):** `tests/e2e/test_cp2_echo.py` passes:
  - sign up a developer;
  - create a CLI token;
  - publish `agents/echo` with the CLI;
  - the build succeeds;
  - sign up a buyer and install echo (ready_to_use);
  - run `{behaviour: ok}` → succeeded;
  - `{behaviour: ask}` → answer the request → succeeded;
  - `{behaviour: crash}` → succeeded on attempt 2.
- **CP3 (demo by hand):** the demo script (§6), run by hand in the browser with the mock LLM.

## 3. Contract tasks (one per owner, first)

These go first so that everyone can work in parallel.

### P1-VK-00: Control-API and policy contracts
- **Deliverables:**
  - `am_contracts/common.py`, `control_public.py` and `control_internal.py` containing every model referenced by the P1 endpoints in [04 §2.1–2.6, §3.1–3.3](04-control-api.md). P2/P3 models may be added later.
  - `services/am_control` FastAPI app with every P1 route declared. Each returns `501 {"error":{"code":"NOT_IMPLEMENTED",...}}` until implemented.
  - `contracts/openapi/control-api.json` exported.
- **Acceptance:** `make contracts-check` passes. The web client types are generated.

### P1-SP-00: Broker, tools and demo-saas contracts
- **Deliverables:**
  - `am_contracts/sdk_api.py`, `broker_internal.py`, `tools.py` (including `load_tool_catalog`) and `demo_saas.py`.
  - `contracts/tools/tool-catalog.yaml` containing **all tools from [05 §6.2](05-broker.md)**, each with full `input_schema` and `output_schema` and its `phase` field.
  - Broker and demo-saas app skeletons with routes returning 501.
  - OpenAPI exports.
- **Acceptance:** the catalog loads and every schema is valid JSON Schema (test). The OpenAPI exports are committed.

### P1-NG-00: Agent-side contracts
- **Deliverables:**
  - `am_contracts/runtime.py`, `llm.py`, `events.py` and `scenario.py`.
  - `contracts/schemas/agent-manifest.schema.json`, `run-event.schema.json` and `scenario.schema.json`.
  - Runtime and LLM-gateway skeletons. OpenAPI exports.
- **Acceptance:** the schemas validate the examples in [07](07-agents-sdk-cli.md) (tests).

## 4. Tasks by owner

Each task lists: days, dependencies, spec references, deliverables and acceptance criteria. "Test doubles" means `respx` mocks built from `am_contracts` models.

### 4.1 VK: control plane and infrastructure

#### P1-VK-01: Repository bootstrap (must be merged first)
- **Status: scaffold already committed.** The repository already contains:
  - the uv workspace and `uv.lock`; every package and service skeleton (`/healthz`, `/readyz`, tests);
  - `am_common` (settings, logging, errors, request ids, health, internal auth, `InternalClient`);
  - the shared Dockerfile, `docker-compose.yml` and Caddyfile; `.env.example`; the Makefile; CI; CODEOWNERS; the PR template;
  - the web scaffold; `scripts/export_openapi.py`; `scripts/doctor.sh`; the e2e smoke tests.

  `make up` brings every service up healthy, and `make lint test contracts-check e2e` passes. **Remaining for VK:** replace the `@*-GITHUB` placeholders in CODEOWNERS, enable branch protection, and confirm CI is green on GitHub. The list below is the definition the scaffold satisfies. Keep it true.
- **Spec:** [02 §1, §2, §6, §7](02-conventions.md), [01 §1–2](01-architecture.md)
- **Deliverables:**
  - Root `pyproject.toml` (uv workspace listing every package and service), `uv.lock`, ruff/mypy/pytest configuration.
  - `Makefile` with all targets from 02 §7. Targets whose content doesn't exist yet are no-ops that print "not yet".
  - `docker-compose.yml`:
    - all services, networks (`am-platform`; `am-agents` with `internal: true`; both with explicit `name:`), volumes `am-pg`, `am-data` and `am-registry`;
    - `container_name: am-broker` on the broker;
    - the runtime mounts `/var/run/docker.sock` and `am-data:/data`;
    - healthchecks;
    - `.env` loading.
  - `infra/caddy/Caddyfile` (routes per 01 §1).
  - `.env.example` with every P1 variable.
  - `packages/am_common`:
    - settings base;
    - structlog config;
    - error envelope and exception handlers, including the 422 shape;
    - request-id middleware;
    - `require_internal_token` dependency;
    - `InternalClient` (httpx with retries per 02 §5);
    - `/healthz` router.
  - `.github/workflows/ci.yml` with jobs `lint`, `unit`, `contracts`, `e2e` (`make up` + `make e2e`).
  - `.github/CODEOWNERS`, PR template, `docs/plan/CHANGE_REQUESTS.md` (empty, containing the format header).
  - The workbook PDFs moved to `docs/workbooks/`.
- **Acceptance:**
  - `make setup && make up` starts postgres, proxy, registry and mailpit, plus placeholder FastAPI apps for every service, all healthy.
  - CI is green on an empty test suite.
  - `curl localhost:8080/api/v1/healthz` is proxied correctly.

#### P1-VK-02: Database schema and migrations
- **Spec:** [03 §1, §4](03-data-model.md)
- **Deliverables:**
  - SQLAlchemy models in `am_control/db/models.py`.
  - Alembic `0001_phase1`.
  - Startup seeding of the platform and certification tenants and the admin user.
  - Async session dependency.
- **Acceptance:**
  - Migration up on an empty DB succeeds.
  - Every constraint in 03 §1 is exercised by a test: duplicate `(run_id, seq)`, `(run_id, key)`, the installation unique index, the audit update/delete trigger raising, the roles check.

#### P1-VK-03: Auth, sessions, CSRF, API tokens, RBAC
- **Spec:** [04 §2.1](04-control-api.md), [01 §5](01-architecture.md)
- **Deliverables:**
  - Endpoints from 04 §2.1.
  - Dependencies `current_user`, `require_role(...)`, and CSRF middleware.
  - Login rate limiting.
- **Acceptance:**
  - Every auth endpoint is tested.
  - A cookie-authenticated mutating request without `X-CSRF-Token` → 403 `CSRF_FAILED`.
  - Bearer tokens skip CSRF.
  - Expired session → 401.
  - Wrong role → 403 `FORBIDDEN`.
  - Another tenant's object → 404.
  - Passwords are stored as argon2id.
  - The token is shown once; only its hash is stored.

#### P1-VK-04: Developer publishing and builds
- **Depends:** P1-NG-01 (`am_manifest`). Until it lands, use a test double that accepts any manifest.
- **Spec:** [04 §2.3, §4.1 `build_version`](04-control-api.md), [01 §6.1](01-architecture.md)
- **Deliverables:**
  - `POST /developer/versions` with all bundle safety checks, plus the developer GET endpoints and the build-log proxy (`GET runtime .../log`).
  - The worker job runner (generic) and the `build_version` handler.
  - P1 publish/list logic: when a build succeeds, `published_at` is set and the agent is listed unless `internal`.
- **Acceptance:**
  - Malicious tarballs (`..`, absolute paths, symlinks, oversize) → `BUNDLE_INVALID`.
  - An invalid manifest → `MANIFEST_INVALID` with errors.
  - A duplicate version → 409.
  - Another developer's slug → 403 `NOT_AGENT_OWNER`.
  - A build success or failure is reflected in `VersionDetail` (runtime mocked).
  - The job runner retries with backoff and goes dead after `max_attempts` (tested with Postgres via testcontainers).

#### P1-VK-05: Catalog and tools endpoints
- **Spec:** [04 §2.2](04-control-api.md) (P1 search semantics, permission mapping)
- **Acceptance:**
  - Only listed agents are returned.
  - `q` keyword search ranks by `ts_rank`.
  - Filters combine.
  - The cursor pagination is stable.
  - `PermissionView` has a title, description and risk for every P1 capability.
  - `installed` is correct for the caller.
  - `GET /tools` returns the catalog view.

#### P1-VK-06: Installations
- **Spec:** [04 §2.4](04-control-api.md) (P1 parts: no policy, pause or upgrade), [01 §6.2](01-architecture.md)
- **Deliverables:**
  - POST/GET/PATCH(config)/DELETE.
  - demo-saas workspace create/delete through `InternalClient`.
  - `sandbox_url`.
- **Acceptance:**
  - Each validation step in 04 §2.4 has a test producing its exact error code, in order.
  - Ready-to-use stores the defaults.
  - Configurable applies schema defaults.
  - A demo-saas failure → 502 `UPSTREAM_ERROR` and no row is created.

#### P1-VK-07: Runs, state machine, worker dispatch, reconciler, SSE
- **Spec:** [04 §2.5, §4](04-control-api.md), [01 §6.3, §6.6, §6.7, §7](01-architecture.md)
- **Deliverables:**
  - Run creation, list/get/events/stream/cancel.
  - `dispatch_run` (broker token mint, runtime container create) and `cleanup_container`.
  - Reconciler items 1–7.
  - The single transition function with optimistic state checks and a `state_changed` event plus audit for every transition.
- **Acceptance (integration tests with Postgres, broker and runtime mocked):**
  - The happy path reaches `succeeded`.
  - Heartbeat loss → `lost` → attempt 2.
  - Container exit without a result → `crashed` → retry. OOM → `oom`.
  - The third failure → `failed`.
  - Active timeout → `failed ACTIVE_TIMEOUT` with no retry.
  - Cancel while `queued`, `running` and `waiting_input`.
  - Two concurrent workers never dispatch the same run (test with 2 runner tasks).
  - SSE delivers events in seq order and closes after the terminal state.

#### P1-VK-08: Internal API for the broker and email
- **Spec:** [04 §3.1–3.3](04-control-api.md) (P1 rows: attempts, input requests, actions, usage, tool-calls, tool-call finish, **policy/evaluate**, backends, status), §4.3, §5. In P1 `policy/evaluate` always returns `allow`, but it already creates the `reserved` row; P2 only adds rules. `make seed` (P1-VK-09) publishes `echo` as the admin
- **Acceptance:**
  - Attempt start is idempotent; a superseded attempt → 409.
  - Events dedupe by `client_event_id` and assign seq atomically under concurrency.
  - The first result wins.
  - An invalid result → `RESULT_INVALID`.
  - Input-request create is idempotent and reopens cancelled requests.
  - The long poll returns within 600 ms of an answer.
  - Actions claim/complete cover all 4 cases.
  - The backends endpoint returns `sandbox` + workspace for helpdesk.
  - Usage and tool-call ingestion create `llm_call`/`tool_call` events.
  - Approval email arrives in Mailpit with a working link.
  - Public `POST /input-requests/{id}/answer` validates the answer against the schema and moves the run back to running.

#### P1-VK-09: End-to-end harness, seed, phase check
- **Deliverables:**
  - `tests/e2e/conftest.py`: helpers to sign up/log in through the proxy (keeping the CSRF cookie), a CLI runner, and `wait_for_run_state(run_id, states, timeout)`.
  - `make seed`.
  - `tests/e2e/test_cp2_echo.py` (CP2) and `tests/e2e/test_phase1_demo.py` (automates §6 with the mock LLM and `support-triage` mock rules).
  - The CI `e2e` job.
- **Acceptance:** `make reset && make up && make seed && make demo-p1-check` passes locally and in CI in under 10 minutes.

### 4.2 NG: agent side, runtime and LLM

#### P1-NG-01: `am_manifest`
- **Spec:** [07 §1](07-agents-sdk-cli.md)
- **Acceptance:**
  - A test per rule code in 07 §1.3.
  - Normalisation applies every default.
  - `derive_capabilities` is sorted and unique.
  - Hypothesis fuzz: no crash on random YAML/dict input; errors only.

#### P1-NG-02: SDK core
- **Spec:** [07 §3.1–3.3](07-agents-sdk-cli.md), [05 §3.1](05-broker.md)
- **Deliverables:** `Agent`, `serve()`, `RunContext`, `BrokerClient` (transport with retries and outage budget), error mapping, heartbeat, `--self-check`.
- **Acceptance (against an in-memory fake transport):**
  - Every row of the outcome table in 07 §3.2, including the exit code.
  - A 6 s broker outage is absorbed; a 30 s outage → `BrokerUnavailable`.
  - Heartbeat `cancel_requested` cancels the run.
  - A `Cancelled` exception is not swallowed by `except Exception`.

#### P1-NG-03: SDK clients
- **Spec:** [07 §3.1, §3.4–3.6](07-agents-sdk-cli.md), [05 §3.2–3.5](05-broker.md)
- **Deliverables:** `llm`, `tools` (including the approval-wait loop, even though P1 never triggers it), `human`, `events` (buffer/flush), `actions.once`, `untrusted`, `redact`.
- **Acceptance:**
  - `response_model` round trip.
  - The choices schema shape is exact.
  - The key regex and the `policy:` prefix are rejected.
  - Events are batched (50/1 s) and the buffer cap is enforced.
  - `once` handles the completed, in-doubt and claimed paths.
  - An evidence body cannot forge the closing marker.
  - Redaction covers every pattern in 07 §3.6.

#### P1-NG-04: Test kit
- **Depends:** P1-SP-02 (`demo_saas_core`). Use a minimal local stub until it lands.
- **Spec:** [07 §6](07-agents-sdk-cli.md), [06 §2.5](06-runtime-llm-demosaas.md)
- **Deliverables:** `FakeBroker` (P1 endpoints), `LlmRuleEngine`, scenario loader, `evaluate_scenario`, the scenario runner used by the CLI, and the **conformance suite** (`agentmkt_testkit/conformance`, parametrised by `--broker-url`/token factory).
- **Acceptance:**
  - Conformance passes against `FakeBroker`.
  - The rule engine passes tests for first match, `per_evidence` with overrides, and minimal-instance fallback.
  - The assertion engine has a test per assertion kind and the path syntax.

#### P1-NG-05: CLI
- **Spec:** [07 §2, §5](07-agents-sdk-cli.md)
- **Acceptance:**
  - `init` for both templates followed by `validate` and `test` passes with no edits.
  - `package` is deterministic (same sha256 twice).
  - `publish` against a mocked API polls until the version is built.
  - Exit codes follow the spec.
  - The credentials file has mode 0600.

#### P1-NG-06: Runtime service
- **Spec:** [06 §1](06-runtime-llm-demosaas.md) (P1: shared `am-agents` network)
- **Deliverables:**
  - Builds (template, SDK wheel baked into the runtime image, push to registry, digest).
  - Containers API, hardening, garbage collection.
  - Docker-marked tests 1–6.
- **Acceptance:**
  - Docker tests 1–6 in 06 §1.3 pass locally and in CI (`ubuntu-latest` has Docker).
  - Building `agents/echo` yields an `image_ref` with a digest, and `--self-check` runs inside the image as UID 65532.

#### P1-NG-07: LLM gateway
- **Spec:** [06 §2](06-runtime-llm-demosaas.md) (P1: mock + anthropic, embed mock, budget file)
- **Acceptance:**
  - Structured-output repair path tested with a fake provider (invalid → repaired → valid; invalid twice → 422 with usage).
  - Cost computation.
  - `mock` mode routes all profiles.
  - Budget exceeded → 429.
  - One live smoke test (skipped unless `AM_ANTHROPIC_API_KEY` is set) for `fast` with a schema.

#### P1-NG-08: Agents `echo` and `support-triage`
- **Spec:** [07 §7.1, §7.2](07-agents-sdk-cli.md)
- **Deliverables:**
  - Both agents, each with a manifest, code and scenarios.
  - echo: one scenario per behaviour that can run locally.
  - support-triage: ≥ 5 scenarios: approve path, reject path, escalate low confidence, max_tickets limit, **injection** (`default` dataset injection tickets).
  - `services/am_llm_gateway/config/mock_rules.yaml` with rules that make support-triage behave realistically in mock mode (the same rules as its scenarios).
- **Acceptance:**
  - `make agent-test A=echo` and `A=support_triage` pass.
  - With a real key, `agentmkt test agents/support_triage --llm live` passes ≥ 4 of 5 scenarios.

### 4.3 SP: broker, demo-saas and web

#### P1-SP-01: Tool catalog
Part of P1-SP-00 (the full catalog with phases). The `am_contracts.tools` loader validates the arguments of every tool's examples.

#### P1-SP-02: `demo_saas_core`
- **Spec:** [06 §3.1–3.3, §3.5–3.6](06-runtime-llm-demosaas.md) (P1: customers, charges, tickets, comments, faq_documents; helpdesk tools; `tax` module with full tables, since it's small)
- **Acceptance:**
  - The `default` dataset is deterministic (same state hash for seed 42) and meets the P1 entity counts and ticket mix, including the 4 injection tickets.
  - Each helpdesk tool's behaviour and errors are tested.
  - Idempotency keys return the stored result.
  - Patches replace or append by id.

#### P1-SP-03: demo-saas service
- **Spec:** [06 §3.4](06-runtime-llm-demosaas.md) (all P1-relevant endpoints, plus the UI with a Tickets tab and an Event log tab)
- **Acceptance:**
  - Admin and tool endpoints are tested.
  - State persists across a restart.
  - Concurrent tool calls on one workspace are serialised.
  - The UI shows a reply posted by a tool call within 5 s (auto-refresh).

#### P1-SP-04: Broker
- **Spec:** [05 §1–3, §5](05-broker.md) (P1: tokens with heartbeat refresh, both listeners (8100/8101), lifecycle, llm, human, actions, tools with the sandbox back end, the reservation/finish reporting path through `policy/evaluate`; no policy rules, vault, knowledge or agents)
- **Acceptance:**
  - Broker tests 1–3 and 7 from 05 §9.
  - NG's conformance suite (`agentmkt_testkit/conformance`) passes against the real broker, with control-api, llm-gateway and demo-saas mocked.
  - Tool calls are reported with `args_redacted`.

#### P1-SP-05: Web skeleton and auth
- **Spec:** [08 §1, routes `/login` `/signup` `/`](08-web-app.md)
- **Acceptance:**
  - Generated API client with CSRF middleware.
  - Login, sign-up and logout work against the real control-api.
  - A 401 redirects with `next`.
  - Layout and area switching by role.

#### P1-SP-06: Marketplace, detail, install wizard, installations
- **Spec:** [08 §2–3.4](08-web-app.md) (P1 parts)
- **Acceptance:**
  - Both delivery modes install from the UI.
  - Configurable mode renders the rjsf form from `configuration_schema` with defaults, and server errors map to fields.
  - The installations list and page (Overview, Runs, Settings) work.

#### P1-SP-07: Run page, run list, approvals
- **Spec:** [08 §3.5, §3.6](08-web-app.md)
- **Acceptance:**
  - Live timeline over SSE with the polling fallback.
  - Every P1 event type renders.
  - The ApprovalCard handles choices and schema forms, every preview block type, the 375 px layout and the `NOT_OPEN` handling.
  - The inbox badge updates within 10 s.
  - Playwright P1 flow passes with axe clean.

#### P1-SP-08: Developer pages
- **Spec:** [08 routes `/developer*`](08-web-app.md)
- **Acceptance:**
  - Agents and versions list.
  - Version page with live build log.
  - Token create (shown once), list and revoke.

## 5. Phase 1 exit criteria (all must hold before the demo)

1. `make reset && make up && make seed && make demo-p1-check` passes in CI.
2. Unit coverage is ≥ 70% for every Python package/service touched in P1.
3. Runtime hardening tests 1–6 pass in CI.
4. The broker passes the SDK conformance suite.
5. The live demo (§6) runs end-to-end with `AM_LLM_PROVIDER_MODE=real` and an Anthropic key, without manual DB edits.
6. Every service README documents how to run it and its implementation decisions.

## 6. Demo script (P1)

Prep: `make reset && make up`. Set `AM_LLM_PROVIDER_MODE=real` and `AM_ANTHROPIC_API_KEY` in `.env`, then run `make seed`.

1. **Developer experience (terminal)**
   1. `agentmkt init demo-agent --template helpdesk && cd demo-agent && agentmkt validate && agentmkt test` → the scaffold passes immediately.
   2. Show `agents/support_triage/agent.yaml`: modes, permissions, config schema.
   3. `agentmkt test agents/support_triage --scenario all` → 5/5 PASS, including the injection scenario.
   4. `agentmkt login` (as dev@demo.local) → `agentmkt publish agents/support_triage` → build log streams → "built, listed".
2. **Buyer, ready-to-use (browser, buyer@demo.local)**
   1. Marketplace → search "support" → open Support Triage. Show the plain-language permissions and the two modes.
   2. Install → Ready to use → approve the permissions → Install.
   3. Open sandbox → the helpdesk shows open tickets, including an injection ticket.
   4. Run now → the run page shows queued → preparing → running, live progress events, and `AI call` events with cost.
   5. The approval card appears (also visible in Mailpit), with a table of drafted replies. The injection ticket is marked "escalate".
   6. Approve → the run succeeds → the summary is shown → the sandbox UI shows the replies posted and the injection ticket escalated.
3. **Buyer, configurable (buyer2@demo.local)**: Install → Configurable → set `tone=formal`, `max_tickets=3`, `sign_off` → Run → approve → the replies use the formal tone and only 3 tickets are processed.
4. **Robustness**
   1. `echo` is internal (not listed), so `make seed` pre-installs it for buyer2 via `POST /api/v1/installations`. Run it with `{"behaviour": "crash"}` → the timeline shows attempt 1 crashed, then attempt 2 succeeded.
   2. Run `{"behaviour": "sleep", "sleep_s": 120}` → Cancel → cancelled within about 10 s.
   3. Show `docker inspect` of an agent container (non-root, read-only, no capabilities, internal network), or the CI output of the runtime hardening tests.
5. **Wrap-up**: show `make demo-p1-check` passing in CI.
