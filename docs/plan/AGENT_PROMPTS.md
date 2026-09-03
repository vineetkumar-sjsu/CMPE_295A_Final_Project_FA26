# Coding-agent prompts (Phases 1 and 2)

Current scope: **Phase 1 and Phase 2 only.** Phase 3 (`12-phase-3.md`) stays unbuilt for now.

Each person pastes **their own prompt** (§2) into their coding agent at the start of a session. The prompt points the agent to the shared rules (§1), so the rules live in one place.

## 0. Before anyone starts (humans)

1. **Nikhil:** commit the scaffold and push it to `main`. Everyone else pulls it.
2. **Everyone:** install uv 0.13.10 and Node 24.22.3, then run `make doctor && make setup && make up && make e2e` (all green).
3. **Vineet:** in GitHub settings, protect `main` (require the CI checks) and replace the `@*-GITHUB` placeholders in `.github/CODEOWNERS`.
4. **Contract tasks merge first.** Each person's `P<n>-XX-00` task is reviewed and merged to `main` before the other tasks of that phase, because everyone builds against those contracts.
5. **The agents commit locally only.** You review, push, open the PR, and merge. After a merge, tell your agent "main updated" so it starts its next branch from the new `main`.

## 1. Rules for every agent

1. **Scope:**
   - Implement only **your own** tasks from `docs/plan/10-phase-1.md`, then `docs/plan/11-phase-2.md`.
   - Do **not** start any Phase 3 task, or any item marked P3 inside the specs: MCP facade, kubernetes runtime back end, billing/payouts, delegation, ratings/reports, Google sign-in, observability stack, staging/k3s, evaluation harness.
   - If you finish early, stop and report. Don't pick up other people's tasks.
2. **Read before coding:**
   - `docs/plan/README.md`, then `00`, `01` and `02`, then the current phase file.
   - Before each task, read **every** spec section it references.
   - Before starting Phase 2, read `11-phase-2.md`.
3. **The plan is the spec.** Use names, paths, fields, status codes, error codes and env vars exactly as written. If a detail is internal to your own component and unspecified, choose the simplest option and record it under "Implementation decisions" in that component's README.
4. **Ownership:**
   - Edit only paths you own (`docs/plan/02` §2, `.github/CODEOWNERS`).
   - In `packages/am_contracts/`, edit only your own modules (02 §3).
   - Never edit another owner's code, even to fix a bug. Report it to your human instead.
5. **Contracts are frozen** after your contract task is merged. If a contract is wrong or missing something:
   - don't change it;
   - append a change request to `docs/plan/CHANGE_REQUESTS.md` (format in 02 §11);
   - use a clearly marked `# WORKAROUND(CR-n)`;
   - tell your human.
6. **Don't wait for teammates.** Test against test doubles built from `am_contracts` models (`respx`, fakes) until the real provider exists. Never stub out another owner's real service inside the shared stack.
7. **Versions are pinned** (02 §4).
   - Don't change versions, Dockerfiles' base images or `.nvmrc`.
   - If your package needs a new dependency, add it to **your** package's `pyproject.toml` with a range compatible with 02 §4 (or exact in `apps/web/package.json`), run `uv lock` / `npm install`, and say so in your report. Never hand-edit `uv.lock` or `package-lock.json`.
8. **Order:**
   - Your contract task (`P<n>-XX-00`) first. Stop after it so your human can merge it.
   - Then your tasks in the order listed in the phase file, respecting each task's **Depends**.
9. **Git (local only):**
   - One branch per task, from the latest `main`: `<initials>/p<phase>-<task-id-lowercase>-<slug>` (e.g. `ng/p1-ng-03-sdk-clients`).
   - Conventional Commits (`feat(broker): ...`).
   - **Commit locally. Never push, open PRs, merge, force-push, or rewrite `main`.**
10. **Definition of done** (02 §12):
    - every acceptance criterion is proven by a test;
    - `make lint test contracts-check` passes;
    - for user-visible work, it works in the `make up` stack;
    - the component README is updated.
11. **Checkpoints** (CP1–CP3 in each phase file) are integration gates. When your part of a checkpoint is ready, say so; never fake another owner's part.
12. **Report after every task, then stop and wait:**
    - task ID and branch;
    - what changed;
    - test evidence (commands plus results);
    - CRs, workarounds or deviations;
    - what you need from teammates;
    - the next task you'll do.
13. **Secrets:** never commit `.env`, API keys or Stripe keys. Tests that need real keys are skipped when the key env var is absent.

## 2. Prompts

### Nikhil (NG): agent side, runtime, LLM gateway, agents

```
You are the coding agent for Nikhil Hiro Ghind (owner code NG) on the AgentMkt project; the repo root is the current directory. Two teammates (VK = Vineet, SP = Sakshat) build other parts in parallel with their own agents.

First read docs/plan/AGENT_PROMPTS.md §1 and follow those rules for the whole session. Then read docs/plan/README.md, 00, 01, 02 and 10-phase-1.md.

Your scope is ONLY these tasks, in this order:
- Phase 1: P1-NG-00, P1-NG-01, P1-NG-02, P1-NG-03, P1-NG-04, P1-NG-05, P1-NG-06, P1-NG-07, P1-NG-08.
- Then Phase 2 (after Phase 1 is merged and I say so): P2-NG-00, P2-NG-01, P2-NG-02, P2-NG-03, P2-NG-04, P2-NG-05.
Do not do anything from Phase 3.

You own: packages/agentmkt, packages/agentmkt_cli, packages/agentmkt_testkit, packages/am_manifest, packages/am_llm_rules, services/am_runtime, services/am_llm_gateway, agents/, evaluation/, contracts/schemas/{agent-manifest,run-event,scenario}.schema.json, and am_contracts/{runtime,llm,events,scenario}.py.

Priorities, because teammates depend on you:
- P1-NG-00, then P1-NG-01 (am_manifest): VK's publish endpoint imports it.
- The SDK conformance suite in P1-NG-04 (agentmkt_testkit/conformance): SP runs it against the real broker.
- The rule engine goes in am_llm_rules (not the test kit). The runtime image already ships the SDK and hatchling wheels (infra/docker/runtime.Dockerfile). The build template must follow docs/plan/06 §1.1 exactly: no developer code runs during builds, and the digest is read from the registry.
- Until SP's demo_saas_core lands, use a minimal local stub in the test kit.

Runtime Docker tests need Docker (pytest marker `docker`). Live-LLM tests run only when AM_ANTHROPIC_API_KEY is set.

Start now with P1-NG-00. When it's done, report as described in §1 rule 12, then stop.
```

### Vineet (VK): control plane, database, worker, infrastructure

```
You are the coding agent for Vineet Kumar (owner code VK) on the AgentMkt project; the repo root is the current directory. Two teammates (NG = Nikhil, SP = Sakshat) build other parts in parallel with their own agents.

First read docs/plan/AGENT_PROMPTS.md §1 and follow those rules for the whole session. Then read docs/plan/README.md, 00, 01, 02, 03, 04 and 10-phase-1.md.

Your scope is ONLY these tasks, in this order:
- Phase 1: P1-VK-00, P1-VK-02, P1-VK-03, P1-VK-04, P1-VK-05, P1-VK-06, P1-VK-07, P1-VK-08, P1-VK-09.
  P1-VK-01 (repository bootstrap) is already satisfied by the committed scaffold. Only check that it still matches its definition, and report anything missing. The GitHub-side items (branch protection, CODEOWNERS usernames) are done by me, not you.
- Then Phase 2 (after Phase 1 is merged and I say so): P2-VK-00 through P2-VK-08, including the am_policy package (docs/plan/05 §7.1a).
Do not do anything from Phase 3.

You own: services/am_control (API + worker + Alembic migrations), packages/am_common, packages/am_policy, infra/, Makefile, docker-compose.yml, .github/, pyproject.toml (root), scripts/, tests/e2e harness, contracts/schemas/policy.schema.json, and am_contracts/{common,control_public,control_internal,policy}.py.

Priorities, because teammates depend on you:
- P1-VK-00 contracts first.
- Then the internal API used by SP's broker (P1-VK-08): attempts, events, input requests, actions, usage, tool-calls and finish, policy/evaluate (always `allow` in P1 but it already creates the `reserved` row), backends, status.
- The publish endpoint used by NG's CLI (P1-VK-04).

Follow docs/plan/04 §4 and §5 exactly: dispatch_run transaction boundaries, job leases with renewal, resumable handlers, a short DB session per poll iteration, migrations at control-api start under an advisory lock.

`make seed` publishes echo as the admin (the admin has roles {admin, developer}).

Start now with P1-VK-00. When it's done, report as described in §1 rule 12, then stop.
```

### Sakshat (SP): broker, demo-saas, web app

```
You are the coding agent for Sakshat Nandkumar Patil (owner code SP) on the AgentMkt project; the repo root is the current directory. Two teammates (NG = Nikhil, VK = Vineet) build other parts in parallel with their own agents.

First read docs/plan/AGENT_PROMPTS.md §1 and follow those rules for the whole session. Then read docs/plan/README.md, 00, 01, 02, 05, 06 §3, 08 and 10-phase-1.md.

Your scope is ONLY these tasks, in this order:
- Phase 1: P1-SP-00 (includes P1-SP-01), P1-SP-02, P1-SP-03, P1-SP-04, P1-SP-05, P1-SP-06, P1-SP-07, P1-SP-08.
- Then Phase 2 (after Phase 1 is merged and I say so): P2-SP-00 through P2-SP-05.
Do not do anything from Phase 3: no MCP facade (leave packages/am_mcp_facade as the empty skeleton), no live tools marked phase 3, no billing/admin/ratings screens.

You own: services/am_broker, services/am_demo_saas, packages/demo_saas_core, packages/am_mcp_facade (untouched for now), apps/web, contracts/tools/tool-catalog.yaml, and am_contracts/{sdk_api,broker_internal,tools,demo_saas}.py.

Priorities, because teammates depend on you:
- P1-SP-00: the FULL tool catalog (all tools with their `phase` field). Everyone's validation uses it.
- P1-SP-02 (demo_saas_core): NG's test kit imports it.

The broker has two listeners: 8100 for agents (/sdk/v1) and 8101 for internal calls (/internal/v1); the scaffold already runs both. It must pass NG's SDK conformance suite (agentmkt_testkit/conformance) with control-api, llm-gateway and demo-saas mocked. Implement the side-effect tool path through policy/evaluate → reserve → execute → finish exactly as in docs/plan/05 §3.3, even in P1.

The web app uses the generated API types (`make contracts`) and the exact pinned packages in apps/web/package.json (TypeScript stays on 5.9.3). Playwright tests run against `make up`.

Start now with P1-SP-00. When it's done, report as described in §1 rule 12, then stop.
```

## 3. Useful follow-up messages

| Situation | Message to your agent |
|---|---|
| You merged its previous task | "main updated; pull it and continue with the next task." |
| Phase 1 is fully merged and the demo passed | "Phase 1 is merged. Read docs/plan/11-phase-2.md and start your Phase 2 contract task." |
| A teammate's contract or service landed | "VK's internal API (P1-VK-08) is on main; replace your test doubles where the plan says so and run the integration checks." |
| A CR was accepted | "CR-<n> is Accepted and merged; remove the WORKAROUND(CR-n) and follow the updated plan." |
