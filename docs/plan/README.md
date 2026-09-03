# Implementation Plan: Autonomous AI-Agent Marketplace

This folder is the **authoritative implementation plan**. We build from scratch: assume no code exists yet. Three developers each drive their own coding agent, and the plan is written so that none of them has to guess.

| Code | Person | Owns (summary) |
|---|---|---|
| **NG** | Nikhil Hiro Ghind | Agent side: SDK, CLI, test kit, manifest validator, runtime service (builds and sandboxed containers), LLM gateway, reference agents, evaluation |
| **VK** | Vineet Kumar | Control plane: PostgreSQL schema, control API (auth, registry, catalog, installations, runs, approvals, policies storage, knowledge, certification orchestration, billing back end), worker, infrastructure, CI, deployment |
| **SP** | Sakshat Nandkumar Patil | Web app (Console, Developer Portal, Admin), capability broker (agent-facing API, tokens, policy enforcement, vault, connectors), demo-saas sandbox, security review |

## Files and reading order

| # | File | Read by |
|---|---|---|
| 0 | [00-assumptions-and-decisions.md](00-assumptions-and-decisions.md): scope, assumptions, decisions, glossary | Everyone, first |
| 1 | [01-architecture.md](01-architecture.md): services, networks, ownership, flows, state machines | Everyone |
| 2 | [02-conventions.md](02-conventions.md): repo layout, tooling, API conventions, error codes, env vars, testing, git, Definition of Done | Everyone |
| 3 | [03-data-model.md](03-data-model.md): full PostgreSQL schema (DDL) per phase | VK (implements); everyone (reference) |
| 4 | [04-control-api.md](04-control-api.md): control API, public `/api/v1` and internal `/internal/v1` | VK (implements); SP and NG (consume) |
| 5 | [05-broker.md](05-broker.md): agent-facing SDK API, run tokens, capabilities, tool catalog, policy enforcement, approvals, vault | SP (implements); NG and VK (consume) |
| 6 | [06-runtime-llm-demosaas.md](06-runtime-llm-demosaas.md): runtime API and hardening, image builds, LLM gateway, demo-saas sandbox | NG and SP (implement); VK (consumes) |
| 7 | [07-agents-sdk-cli.md](07-agents-sdk-cli.md): manifest, bundle, SDK interface, events, CLI, test kit, scenarios, reference-agent specs | NG (implements); everyone (reference) |
| 8 | [08-web-app.md](08-web-app.md): routes, screens, components, UX rules | SP |
| 9 | [10-phase-1.md](10-phase-1.md): **Phase 1** tasks and demo (walking skeleton) | Everyone |
| 10 | [11-phase-2.md](11-phase-2.md): **Phase 2** tasks and demo (trust layer) | Everyone |
| 11 | [12-phase-3.md](12-phase-3.md): **Phase 3** tasks and demo (complete marketplace, evaluation, staging) | Everyone |

**Agent prompts:** [AGENT_PROMPTS.md](AGENT_PROMPTS.md) has the ready-to-paste prompts for each person's coding agent, plus the rules every agent follows. Current scope: Phases 1–2.

## Phases at a glance

| Phase | Milestone | Theme | Demo deliverable |
|---|---|---|---|
| **1** | M2 | Walking skeleton | A developer publishes the *support-triage* agent with the CLI. The platform builds it. A buyer installs it in either delivery mode and runs it in a hardened container with a real LLM. The run is watched live, the buyer approves drafted replies, and the replies appear in the sandbox helpdesk. Cancel and crash-retry both work. |
| **2** | M3 | Trust layer | *support-refund* agent with Stripe (test mode), buyer credentials in the vault, policies with spend caps and approval rules, knowledge-base answers, webhook and schedule triggers, automatic certification (pass^4, injection ASR) shown on the listing, semantic search, pause/revoke, audit log, cost view, per-run network isolation |
| **3** | M4 | Complete marketplace | *dynamic-pricing* and *invoicing-tax* agents, billing and developer payouts (Stripe test), ratings and reports with admin review, Google sign-in, agent-to-agent delegation, an MCP facade for tools, observability dashboards, staging on single-node k3s (AWS VM, Helm, TLS, gVisor Pods, NetworkPolicies), evaluation report (RQ3–RQ6) |
| After P3 | M4 | Paper, Expo, fixes | Final release `v1.0.0` |

There is no week-by-week schedule. Phases run in order; a phase is done when its exit criteria pass. Each phase file lists its work in dependency order, with integration checkpoints as gates.

## How to use this plan with a coding agent

Give your agent these instructions verbatim at the start of every session:

```
You are implementing part of the Autonomous AI-Agent Marketplace.
Read docs/plan/README.md, 00-assumptions-and-decisions.md, 01-architecture.md and 02-conventions.md first.
Then read the phase file for the current phase and every spec section referenced by the task you are working on.
Rules:
1. Implement exactly what the plan specifies: names, paths, fields, status codes, error codes.
2. Only modify files you own (see the ownership table in 02-conventions.md and .github/CODEOWNERS).
3. Never change a contract (anything under contracts/, packages/am_contracts/, or an API/schema defined in docs/plan)
   on your own. If a contract is wrong or missing something, stop and write the proposed change into
   docs/plan/CHANGE_REQUESTS.md (format defined in 02-conventions.md), then continue with a clearly marked workaround.
4. If a detail is internal to your own component and the plan does not specify it, choose the simplest option
   and record the choice in your component's README under "Implementation decisions".
5. Every task ends with tests that prove its acceptance criteria. Run `make lint test` before you finish.
```

## Precedence

When documents conflict, the order of precedence is:
1. `docs/plan/*` (this plan)
2. `docs/plan/CHANGE_REQUESTS.md`, but only entries marked **Accepted**
3. `project_details.md`, the workbooks and the design spec (background only)
