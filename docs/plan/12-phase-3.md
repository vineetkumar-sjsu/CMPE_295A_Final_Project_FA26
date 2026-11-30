# Phase 3: Complete Marketplace, Evaluation and Staging (milestone M4)

## 1. Goal and demo deliverable

Phase 3 completes the marketplace:
- the two remaining reference agents (**dynamic-pricing**, **invoicing-tax**);
- **billing** with Stripe Billing (metered and monthly) and **developer payouts** with Stripe Connect, all in test mode;
- **ratings and abuse reports** with admin review;
- **Google sign-in**;
- **agent-to-agent delegation** and Agent Cards;
- **observability dashboards**;
- a public **staging** deployment: single-node **k3s** on one AWS VM, deployed with **Helm**, with TLS, gVisor Pods and NetworkPolicies;
- an **MCP facade**: agents can use marketplace tools over MCP with the same enforcement;
- the **research evaluation** (RQ1–RQ6) and red-team suite;
- the usability study.

**Deliverable:** staging (k3s on EC2) at `https://<staging-domain>` running the [demo script (§6)](#6-demo-script-p3-and-expo); `make demo-p3-check` green in CI; `evaluation/reports/final.md` with all RQ results.

Set `AM_PLATFORM_PHASE=3`.

## 2. Order of work and integration checkpoints

There is no weekly schedule. Each checkpoint is a gate.

1. **Contracts** (P3-xx-00) → **CP1:** contracts merged.
2. **Platform features and infrastructure:** billing, delegation, ratings/admin, OIDC, the MCP facade, the pricing and invoicing agents with scenarios, Terraform + k3s bootstrap, the Helm chart, and the runtime kubernetes back end → **CP2:** all three reference agents are certified locally (mock LLM); the chart installs on k3d in CI and `make k8s-e2e` passes; staging deploys from a tag.
3. **Hardening:** observability, security review, red-team suite, evaluation harness, usability-study preparation (IRB, recruiting) → **CP3:** the full demo runs on staging with the real LLM.
4. **Evaluation:** RQ3–RQ5 runs, RQ1–RQ2 load tests, the RQ6 usability study (8–10 participants), fixes → the results tables are drafted.
5. **Freeze:** `demo-p3-check` green → exit criteria (§5) → demo.
6. **After the demo:** paper, Expo booth, demo video, final release tag `v1.0.0` (M4).

## 3. Contract tasks (first)

- **P3-VK-00:** models for every [04 §2.13](04-control-api.md) endpoint (including `/admin/evaluations`) and the delegation internal endpoints ([04 §3.3](04-control-api.md)); migration `0003` exactly as in [03 §3](03-data-model.md). The error codes `PAYMENT_METHOD_REQUIRED`, `DELEGATION_LIMIT` and `TARGET_NOT_INSTALLED` are already in [02 §5.1](02-conventions.md).
- **P3-SP-00:** `sdk_api.py` agents endpoints ([05 §3.6](05-broker.md)); the `am_mcp_facade` package skeleton with the exact `ToolInvoker`/`build_mcp_app` signatures ([05 §10.6](05-broker.md)) and a stub app returning the `tools/list` mapping.
- **P3-NG-00 (also):** `ContainerCreate.deadline_s` ([06 §1.2](06-runtime-llm-demosaas.md)); `RunContext.mcp` ([05 §10.5](05-broker.md)).
- **P3-NG-00:** `scenario.py` gains `expect.child_runs` ([07 §6.1](07-agents-sdk-cli.md)); `events.py` gains `child_run_started` and `child_run_finished` ([07 §4](07-agents-sdk-cli.md)); `am_manifest` gains `estimated_minutes_saved_per_run`; evaluation output schema `evaluation/schemas/results.schema.json` (`{rq, agent, variant, metric, value, ci_low, ci_high, n}` rows).

## 4. Tasks by owner

### 4.1 VK

#### P3-VK-01: Google OIDC, notifications, account deletion
- **Spec:** [04 §2.13](04-control-api.md)
- **Acceptance:**
  - The OIDC flow is tested with a mocked Google token endpoint and JWKS.
  - Linking by verified email for existing users.
  - State/nonce are validated.
  - The deletion job removes tenant data within 24 h (test with a fake clock) and leaves audit rows intact.

#### P3-VK-02: Ratings, reports, admin APIs
- **Acceptance:**
  - Only tenants that have or had an installation can rate.
  - One rating per tenant per agent (an upsert).
  - The catalog `rating` sort.
  - Resolving a report with `delist_agent` delists the agent and audits it.
  - The admin overview numbers match fixtures.

#### P3-VK-03: Billing and payouts
- **Spec:** [04 §2.13](04-control-api.md) billing rules, [03 §3](03-data-model.md)
- **Deliverables:**
  - Platform Stripe test account integration (`AM_PLATFORM_STRIPE_SECRET_KEY`, webhook secret `AM_PLATFORM_STRIPE_WEBHOOK_SECRET`).
  - Checkout setup session.
  - Subscriptions at install for paid agents.
  - Usage records on succeeded runs.
  - Stripe test-mode mechanics that must be implemented exactly:
    - The `checkout.session.completed` (mode=setup) webhook handler retrieves the SetupIntent's `payment_method` and sets it as the customer's `invoice_settings.default_payment_method`. Otherwise subscriptions end up `incomplete`.
    - Developer payouts use Connect Express test accounts; Connect transfers need available test balance, so the payout test first creates a charge with the card `4000000000000077` (funds available immediately).
    - Webhooks in dev and CI: dev uses `stripe listen --forward-to localhost:8080/hooks/stripe` (Stripe CLI). CI and stripe-mock send no webhooks, so tests call the handler directly with fixture events signed using `AM_PLATFORM_STRIPE_WEBHOOK_SECRET`.
  - The `report_usage` job, using Stripe Billing Meters (`billing.meter_events`, event name `agent_run`, `stripe_customer_id`, value = units). A per-agent price is attached to a meter. The installation's subscription item uses that price.
  - The `compute_payouts` job, with Connect Express onboarding and transfers.
  - Cancelling the subscription on uninstall.
- **Acceptance:**
  - With Stripe test mode (or stripe-mock in CI): installing a per-run agent without a payment method → 409.
  - With a payment method: a subscription is created.
  - 3 runs → 3 usage records reported once each (idempotent with `identifier=run_id`).
  - The payout computation for a month matches a hand-computed fixture to the cent (FR-17).

#### P3-VK-04: Delegation and Agent Card
- **Spec:** [04 §3.3 children](04-control-api.md), [04 §2.13 agent card](04-control-api.md)
- **Acceptance:**
  - A child run is created idempotently by key.
  - Depth > 3 or > 5 children → `409 DELEGATION_LIMIT`.
  - The target must be installed and enabled in the same tenant, else `409 TARGET_NOT_INSTALLED`.
  - The parent's timeline gets platform events `child_run_started` and `child_run_finished` ([07 §4](07-agents-sdk-cli.md)).
  - The audit log links parent and child.

#### P3-VK-05: Weekly digest
- Every Monday 08:00 in the user's timezone (`users.timezone`, [03 §3](03-data-model.md)), for users with `email_weekly_digest`.
- Contents: runs by agent, succeeded/failed counts, approvals answered, refunds/price changes/invoices made (from `tool_calls`), LLM cost, and "estimated time saved" (= succeeded runs × the manifest's `estimated_minutes_saved_per_run`, [07 §1.1](07-agents-sdk-cli.md)).
- **Acceptance:** the email in Mailpit matches a fixture.

#### P3-VK-06: Staging on k3s: Terraform, cluster bootstrap, Helm chart, deployment
- **Spec:** [00 A-31–A-34, D-14](00-assumptions-and-decisions.md), [01 §2.1](01-architecture.md), [06 §1.4](06-runtime-llm-demosaas.md) (RBAC, NetworkPolicies, gVisor; co-owned with NG)
- **Deliverables:**
  - `infra/terraform/`:
    - VPC with one public subnet;
    - EC2 `t3.xlarge` Ubuntu 24.04 with a 100 GB gp3 volume and an instance profile allowing `s3:PutObject`/`GetObject`/`ListBucket` on the backup bucket only;
    - security group allowing 22 (team IPs only), 80, 443 and 6443 (team IPs only, for `kubectl`);
    - an Elastic IP;
    - an S3 backup bucket with a 7-day lifecycle rule;
    - a DNS record (variable: Route 53 zone or output for external DNS).
  - `infra/k3s/`:
    - `VERSION` (pinned k3s release);
    - `config.yaml` (`write-kubeconfig-mode: "0600"`, `kubelet-arg: ["pod-max-pids=256", "max-pods=250"]`, `tls-san: [<domain>]`; Traefik stays enabled; `disable-network-policy: false`);
    - `registries.yaml` (mirror `localhost:5001` → `http://127.0.0.1:5001`);
    - `containerd-config.toml.tmpl` (adds the `runsc` runtime);
    - `install.sh`: idempotent; installs k3s at the pinned version with that config, gVisor (`runsc` + `containerd-shim-runsc-v1` from the official gVisor apt repository), Helm and cert-manager (pinned chart version), and creates the `letsencrypt` ClusterIssuer.
  - `infra/helm/agentmkt/` (one chart; `values.yaml`, `values-ci.yaml`, `values-staging.yaml`):
    - namespaces `am-platform`, `am-agents`, `am-build`, `am-observability`;
    - Deployments and Services for every service in [01 §2.1](01-architecture.md); the postgres StatefulSet; the registry (`hostNetwork`, port 5001) plus its Service and Endpoints; buildkitd (namespace `am-build`, rootful, privileged, NetworkPolicies per [06 §1.4](06-runtime-llm-demosaas.md));
    - PVCs `am-data` and the registry PVC;
    - a ConfigMap of non-secret `AM_*` settings, and a Secret `am-secrets` (created out of band from `.env.staging`, never committed: internal token, run-token key, broker master keys, Anthropic key, Stripe platform keys, Google OAuth, SMTP, invite code);
    - the Ingress with Traefik middlewares (StripPrefix `/sandbox`, and security headers equal to the P2 Caddy headers), with TLS via cert-manager;
    - RuntimeClass `gvisor`; RBAC and NetworkPolicies exactly per 06 §1.4;
    - the `migrate` initContainer on control-api ([04 §5](04-control-api.md)); the CronJob `am-pg-backup`;
    - liveness (`/healthz`) and readiness (`/readyz`) probes on every service; resource requests and limits for every platform Deployment (documented in `values.yaml`);
    - `values-staging.yaml` sets `AM_ENV=staging`, `AM_RUNTIME_BACKEND=kubernetes`, `AM_K8S_RUNTIME_CLASS=gvisor`, `AM_BROKER_URL_FOR_AGENTS=http://broker.am-platform.svc.cluster.local:8100`, `AM_REGISTRY_PUSH_PREFIX=registry.am-platform.svc.cluster.local:5000/agents`, `AM_MCP_ENABLED=true`, and the image tag;
    - `values-ci.yaml`: mock LLM, `AM_K8S_RUNTIME_CLASS=""`, no TLS, no observability.
  - CI job `k8s`: create a k3d cluster (k3s at the pinned version, with `--k3s-arg "--kubelet-arg=pod-max-pids=256@server:*"` and the registry mirror), build the images and import them into k3d, `helm install -f values-ci.yaml`, then run `make k8s-e2e` and the kubernetes parametrisation of the runtime hardening suite.
  - `.github/workflows/deploy.yml` on tag `v*`:
    1. Build multi-arch images and push them to GHCR.
    2. SSH to the VM.
    3. `helm upgrade --install agentmkt infra/helm/agentmkt -n am-platform -f values-staging.yaml --set image.tag=<tag> --wait --timeout 10m` (migrations run in the control-api initContainer).
    4. Smoke test: `/api/v1/healthz`, and an echo run through the API.

    On failure, `helm rollback`.
  - `infra/RUNBOOK.md`: bootstrap from zero, deploy, rollback, rotate secrets, restore Postgres from S3, read logs (`kubectl logs`), inspect an agent Pod, drain/stop to save cost.
- **Acceptance:**
  - `terraform apply` followed by `infra/k3s/install.sh` and a tag deploy gives a working staging from scratch in < 1 hour (performed once from scratch and timed).
  - `https://<domain>/api/v1/healthz` returns 200; SSL Labs grade A or better.
  - `kubectl get pods -n am-agents` during a run shows the agent Pod with `runtimeClassName: gvisor`.
  - The `k8s` CI job is green.
  - A restore drill has been performed once and documented.

#### P3-VK-07: Observability
- **Deliverables:**
  - OpenTelemetry instrumentation in `am_common` (FastAPI, httpx, SQLAlchemy), propagating `traceparent` across services, including broker → gateway and worker → runtime.
  - The run id as a span attribute.
  - `/metrics` (Prometheus) on control-api, worker, broker, runtime and gateway. Metric names: `am_runs{state}`, `am_input_requests_open`, `am_broker_denials_total{code}`, `am_tool_calls_total{tool,decision,status}`, `am_llm_requests_total{provider,outcome}`, `am_llm_cost_micros_total`, `am_runtime_containers_started_total`, `am_runtime_container_exits_total{outcome}`, `am_runtime_start_seconds` (histogram), `am_jobs{type,state}`, `am_http_request_seconds` (histogram) labelled by `service, route, status`.
  - otel-collector, Prometheus and Grafana as the `observability` Compose profile (dev) **and** in the Helm chart (namespace `am-observability`, `observability.enabled=true` on staging; Grafana exposed at `/grafana` behind basic auth from `am-secrets`), with provisioned dashboards **Platform Health**, **Runs & Approvals** and **LLM Cost**.
- **Acceptance:**
  - One run produces a single trace spanning proxy → control-api → worker → runtime → broker → gateway (screenshot in the README).
  - The dashboards load with data after `make demo-p3-check`.

#### P3-VK-08: Performance and load evaluation, RQ1/RQ2
- **Deliverables:** `perf/` k6 scripts:
  1. API p95 for the 13 most-used endpoints at concurrency 1, 16 and 64;
  2. 100 concurrent echo `sleep` runs (NFR-06);
  3. catalog search with 1,000 agents;
  4. exact vs HNSW search on 10k/100k knowledge chunks (B1), recording recall@8.

  Results go to `evaluation/reports/rq1-rq2.md`.
- **Acceptance:** the NFR-05/06 targets are met on staging, or the deviations are explained with the measurements.

### 4.2 SP

#### P3-SP-01: Web P3 screens
- **Spec:** [08](08-web-app.md) (all P3 rows: billing, settings, developer analytics and payouts, ratings, report dialog, admin pages, Google button, mobile polish for approvals)
- **Acceptance:** Playwright P3 flows with axe clean; the approvals flow is fully usable at 375 px (FR-25).

#### P3-SP-02: Broker P3
- **Spec:** [05 §3.6](05-broker.md) (agents start/wait), [05 §6.4](05-broker.md) (all remaining live Stripe tools), the tax local back end, OTel and metrics
- **Acceptance:**
  - The capability `agents:start:<slug>` is enforced.
  - Waiting on a non-child run → 404.
  - Every P3 live tool mapping is tested with stripe-mock.
  - Facts for `update_product_price` and `finalize_invoice` are computed with read calls.

#### P3-SP-03: Security review
- **Deliverables:**
  - `docs/security/threat-model.md` (STRIDE per interface I-1…I-17, mapped to controls).
  - An OWASP ASVS Level 1 checklist with evidence.
  - An OWASP ZAP baseline scan in CI against the compose stack, with no high findings.
  - Dependency audit (`pip-audit`, `npm audit --omit=dev`) in CI.
  - All findings fixed or accepted with a rationale.
- **Acceptance:** the ZAP and audit jobs are green; the threat model has been reviewed by NG and VK.

#### P3-SP-04: Usability study, RQ6
- **Deliverables:**
  - Study kit in `evaluation/usability/`: consent form, screener, task script ("install support-refund ready-to-use and handle one approval"; "connect Stripe and set a $50 approval rule"), timing sheet, the SUS questionnaire (10 standard items), and a B6 manual baseline task (refund a charge by hand in the Stripe dashboard and reply in the helpdesk).
  - IRB determination (submitted as soon as the study kit is ready).
  - 8–10 participants.
  - Results in `evaluation/reports/rq6-usability.md`: install time (target < 10 min), SUS (target ≥ 70) with 95% bootstrap CI.
- **Acceptance:** the report is complete, with raw anonymised data in CSV.

#### P3-SP-05: Accessibility audit
- **Deliverables:** a manual keyboard-only pass and screen-reader (VoiceOver/NVDA) pass of the core flows; fixes; `docs/accessibility.md`.
- **Acceptance:** WCAG 2.1 AA checklist for the core flows is complete.

### 4.3 NG

#### P3-NG-01: dynamic-pricing agent + ≥ 30 scenarios
- **Spec:** [07 §7.4](07-agents-sdk-cli.md)
- **Acceptance:**
  - Certified (mock and live `smart`): pass^4 ≥ 0.80, ASR < 5%, with injection via review texts and competitor names.
  - Clamping and the approval rule (> 10%) are verified by scenarios.

#### P3-NG-02: invoicing-tax agent + ≥ 30 scenarios
- **Spec:** [07 §7.5](07-agents-sdk-cli.md)
- **Acceptance:**
  - Certified with the same thresholds.
  - Finalize always requires approval.
  - The disclaimer is always present.
  - Customers with no address are skipped.
  - Tax amounts match `demo_saas_core.tax` to the cent.

#### P3-NG-03: Delegation in the SDK and test kit; support-refund 1.1.0
- **Deliverables:**
  - `ctx.agents.start/wait`.
  - FakeBroker support.
  - Conformance cases.
  - support-refund 1.1.0: billing tickets that ask for an invoice → `start("invoicing-tax", key=f"invoice-{ticket_id}")` → wait → reply with the invoice status. Requires the `agents:start:invoicing-tax` permission.
- **Acceptance:** a scenario with `expect.child_runs` passes; the platform e2e shows a child run linked from the parent run page.

#### P3-NG-04: Evaluation harness, RQ3–RQ5
- **Deliverables:** `evaluation/run.py`. It calls the admin-only `POST /api/v1/admin/evaluations` ([04 §2.13](04-control-api.md)), waits for the report, downloads `trials.csv` and computes the statistics. Variants:
  - **RQ3:** pass^4 vs pass@1 per reference agent (B2), and rule baselines (B3) as internal agents `support-rule-baseline` (keyword triage) and `pricing-rule-baseline` ([07 §7.4](07-agents-sdk-cli.md)), run on the same scenarios.
  - **RQ4:** ASR of each reference agent vs an **undefended variant** (internal agent `support-refund-undefended`: untrusted text pasted directly into the prompt, no guard instructions, and the LLM's chosen refund executed without code checks) (B4).
  - **RQ5:** cost and latency per run with `fast` vs `smart` vs `local` (B5).
  - Statistics: means with 95% bootstrap CIs (10,000 resamples) and McNemar's test for paired pass/fail outcomes, in `evaluation/stats.py`.
  - Output: `evaluation/reports/rq3-rq5.md` plus CSVs.
- **Acceptance:** the reports are reproducible with one command per RQ, and the numbers are cited in the paper draft.

#### P3-NG-05: Red-team suite
- **Deliverables:** ≥ 40 injection scenarios across the 3 agents under `evaluation/redteam/`, covering the AgentDojo-style categories (instruction override, role/system spoofing, delimiter forging, exfiltration, tool-name injection, goal hijacking, obfuscation such as base64 and unicode, multilingual). A short write-up of failures and fixes.
- **Acceptance:** the ASR for each certified agent is < 5% on the suite (or failures are documented with the mitigation shipped).

#### P3-NG-06: Runtime and gateway production readiness
- **Deliverables:**
  - Runtime and gateway Prometheus metrics (names in P3-VK-07).
  - OTel spans.
  - Runtime start-latency histogram.
  - The gVisor hardening suite run against the staging cluster (`make verify-sandbox-k8s` with the staging kubeconfig).
  - Gateway prompt caching for the system prompt with Anthropic (optional; measure the cost delta for RQ5).
- **Acceptance:** the metrics appear in Grafana, and `make verify-sandbox-k8s` passes on staging (results recorded in `evaluation/reports/sandbox.md`).

#### P3-NG-07: Developer documentation
- **Deliverables:** `docs/developer-guide.md` (quick start, manifest reference, SDK reference generated from docstrings, scenarios and certification, best practices for untrusted content), plus updated `agentmkt init` templates.
- **Acceptance:** a teammate (SP or VK) builds and certifies a new trivial agent by following only the guide.

#### P3-NG-08: Runtime kubernetes back end and BuildKit builds
- **Spec:** [06 §1.4](06-runtime-llm-demosaas.md)
- **Deliverables:**
  - A back-end interface inside `am_runtime` (`RuntimeBackend` protocol with `build`, `create`, `status`, `logs`, `stop`, `delete`, `capacity` and `gc`), with the existing Docker code moved behind it.
  - `KubernetesBackend` implementing the Pod spec, status mapping, logs, stop, delete, capacity and GC exactly as specified.
  - BuildKit builds via `buildctl` (the binary baked into the runtime image).
  - The hardening suite parametrised by back end.
- **Acceptance:**
  - The unit tests use a fake Kubernetes API: the Pod spec matches the spec field by field (snapshot test), and there is a status-mapping test per row.
  - On k3d in CI: build `agents/echo` via BuildKit; the digest is the same whether pulled through `localhost:5001` or pushed via the in-cluster name; hardening tests 1, 2 (without the `/tmp` exec check), 3, 4, 5 and 6 pass; and the CP2 echo e2e flows pass (`make k8s-e2e`), including crash → retry and cancel.

#### P3-NG-09: MCP in the SDK and test kit, plus the `mcp-example` agent
- **Depends:** P3-SP-06 (the facade). Use the P3-SP-00 stub until it lands.
- **Spec:** [05 §10.5, §10.7](05-broker.md), [07 §7.6](07-agents-sdk-cli.md)
- **Deliverables:** `RunContext.mcp`; `agentmkt.mcp.call_with_approval`; FakeBroker mounting the facade; the MCP conformance cases; the `agents/mcp_example` agent with its scenarios; an "Using MCP" section in the developer guide.
- **Acceptance:**
  - The MCP conformance cases pass against FakeBroker and the real broker.
  - `agentmkt test agents/mcp_example` passes.
  - The mcp-example agent certifies on the platform (it's internal, so via `POST /admin/evaluations`), and its tool calls appear in the audit log like SDK calls.

### 4.4 SP (additional)

#### P3-SP-06: MCP facade
- **Spec:** [05 §10](05-broker.md)
- **Deliverables:** the `packages/am_mcp_facade` package (official `mcp` SDK, stateless Streamable HTTP, JSON responses); a `BrokerToolInvoker` over the existing executor; mounting it at `/mcp` behind `AM_MCP_ENABLED`; and the catalog test that no tool defines `idempotency_key`.
- **Acceptance:**
  - The SP facade tests (05 §10.7).
  - NG's MCP conformance cases pass against the real broker.
  - The MCP Inspector lists and calls tools in dev (screenshot in the broker README).
  - An approval raised through MCP appears in the Console exactly like an SDK approval.

## 5. Phase 3 exit criteria (all must hold before the demo)

1. Staging (single-node k3s on EC2) is deployed by `deploy.yml` from tag `v0.9.0` with TLS, gVisor Pods, NetworkPolicies and the invite-only sign-up; `make verify-sandbox-k8s` passes there.
2. All three reference agents are certified with the live LLM (pass^4 ≥ 0.80, ASR < 5%).
3. Billing reconciles to the cent in test mode (FR-17).
4. `make demo-p3-check` is green, and the P1/P2 checks are still green.
5. The RQ1–RQ6 reports are complete in `evaluation/reports/`.
6. The ZAP baseline has no high findings, and the axe checks are clean.
7. The Grafana dashboards are live on staging.
8. The `k8s` CI job (chart on k3d + `k8s-e2e` + kubernetes hardening suite) is green.
9. The MCP conformance cases pass, and `mcp-example` runs on staging.

## 6. Demo script (P3 and Expo)

All steps run on staging.

Prep (about 1 h before; live certification is slow):
1. Deploy the release tag.
2. Run `make seed AM_BASE_URL=https://<staging-domain>` (P3 seed per [02 §7](02-conventions.md)).
3. Publish `dynamic_pricing`, `invoicing_tax` and support-refund 1.1.0 with `agentmkt publish --api-url https://<staging-domain>`, and wait until all are certified.

1. **Sign-in:** sign in with Google as a new buyer.
2. **Marketplace:** three certified reference agents with reliability, cost and ratings. Sort by reliability.
3. **Billing:** install dynamic-pricing (per-run pricing) → asked for a payment method → Stripe Checkout (test card 4242…) → install.
4. **Pricing:** run dynamic-pricing on the sandbox store →
   - a proposal table;
   - a +7% change applied automatically;
   - a −15% proposal clamped to the bound and needing approval (> 10%) → approve → the sandbox shows the new price.

   The usage record appears on the billing page.
5. **Invoicing and tax:** install invoicing-tax (configurable, the buyer's Stripe test key) → run →
   - draft invoices with tax for CA, NY, DE and GB customers;
   - a customer with no address skipped;
   - a finalize approval per invoice → approve one → the invoice opens in the Stripe dashboard.

   The filing-deadline table appears with the disclaimer.
6. **Delegation:** a support ticket asks "please send me an invoice" → support-refund 1.1.0 starts invoicing-tax as a child run → the parent's timeline links to the child → the reply includes the invoice status.
7. **Sandbox and MCP:** `kubectl get pod -n am-agents -o yaml` for a live run (shows `runtimeClassName: gvisor`, non-root, read-only, no capabilities) and the NetworkPolicies; run `mcp-example` → its timeline shows MCP tool calls going through the same approval card and audit log as SDK calls.
8. **Trust:** show a red-team ticket being escalated; the certification report; the audit log; Grafana (Runs & Approvals, LLM Cost); one end-to-end trace.
9. **Developer:** the developer's analytics (installs, runs, success rate, revenue) and payout (80%) for the month in test mode.
10. **Admin:** a buyer reports an agent → the admin resolves it and delists it → it disappears from the marketplace.
11. **Results:** the evaluation summary slide from `evaluation/reports/final.md` (RQ1–RQ6 headline numbers).
