# am-control

Owner: **VK**. Control API (public `/api/v1`, inbound `/hooks`, internal `/internal/v1`) and the
worker (job queue, dispatcher, reconciler, scheduler, certification). It is the only component
that talks to PostgreSQL.

Spec: `docs/plan/03` (schema), `docs/plan/04` (API + worker), `docs/plan/01 §6–7` (flows, state
machines), `docs/plan/05 §7` (policy).

## Run

```bash
uv run python -m am_control.api      # migrates (advisory lock 727274), seeds, serves :8000
uv run python -m am_control.worker   # waits for control-api health, then runs the loops
uv run python -m am_control.migrate  # alembic upgrade head only (make migrate in the stack)
make test-am_control                 # needs Docker (testcontainers starts pgvector/pg16)
```

Set `AM_TEST_DATABASE_URL=postgresql+psycopg://...` to run the tests against an existing,
empty database instead of a testcontainer.

## Layout

| Path | Contents |
|---|---|
| `migrations/versions/0001_phase1.py`, `0002_phase2.py` | normative DDL from 03 §1–§2, forward-only |
| `db/models.py`, `db/session.py` | SQLAlchemy 2 async ORM, engine (`pool_size=20`, `max_overflow=20`, `pool_pre_ping`) |
| `deps.py` | `AppContext`, DB session dependency, sessions/API tokens, CSRF, `require_role` |
| `routes/` | `auth`, `catalog`, `developer`, `installations`, `runs` (+ input requests), `phase2` (connections, schedules, knowledge, usage, audit, webhooks, `/hooks`), `internal` |
| `services/runs.py` | the run state machine: `transition()`, `create_run()`, `finish_attempt_and_maybe_retry()` (04 §4.2) |
| `services/input_requests.py` | create/reopen, answer, expire |
| `work/runner.py` | job queue: `FOR UPDATE SKIP LOCKED`, 60 s lease renewed every 20 s, `10 s × 2^n` backoff, `dead` |
| `work/handlers.py` | `build_version`, `dispatch_run`, `cleanup_container`, `send_email`, `embed_agent_version`, `process_document` |
| `work/reconciler.py` | reconciler items 1–9 (04 §4.2) |
| `work/scheduler.py`, `work/maintenance.py` | schedules (P2), sessions/retention/stuck jobs |
| `work/certification.py`, `work/evaluation.py` | `certify_version` (01 §6.8, 04 §4.4) |

## Implementation decisions

- **Phase switch.** `AM_PLATFORM_PHASE` selects P1 vs P2 behaviour where the plan differs:
  publish-on-build (P1) vs `cert_state=pending` + `certify_version` (P2); keyword vs hybrid
  search; scheduler loop and retention only from P2. Internal versions never need certification.
- **Optimistic transitions.** Every run transition is `UPDATE runs ... WHERE id=? AND state=?`
  after a `SELECT ... FOR UPDATE`; a lost race is a no-op. Each transition writes a
  `state_changed` event and a `run.state_changed` audit row.
- **Event sequence numbers** come from `runs.event_seq` (`UPDATE ... RETURNING`), which also
  serialises concurrent event batches per run.
- **Reconciler concurrency.** No leader election: each fix re-reads and locks the run/attempt in
  its own short transaction and checks the expected state, so two workers cannot double-apply.
  Runtime HTTP calls are never made inside a transaction. The "stop once" marker for cancelling
  runs is `run_attempts.error_code = 'STOP_REQUESTED'` (overwritten when the attempt finishes).
  The 5 s exit grace is tracked in memory per worker (first time the container was seen exited).
- **Retry delays** are `[5, 30]` s for attempts 1 and 2 (the last value repeats if
  `AM_MAX_RUN_ATTEMPTS` is raised). Retryable outcomes: `lost`, `crashed`, `oom`, and `failed`
  with `retryable=true`.
- **Cleanup jobs** use `dedupe_key = cleanup:<container_ref>`; results schedule them 60 s later.
- **Login rate limit** (10 failures / 15 min per email) is kept in process memory: per instance,
  reset on restart. Good enough for a single control-api; documented here as a known limit.
- **Sessions:** `last_seen_at` is updated at most once a minute; expiry is absolute.
- **Admins** pass every role check (`buyer`, `developer`), and see all tenants in `GET /audit`.
- **Catalog ranking** is computed in Python over the filtered candidate rows (≤ a few thousand),
  which keeps one code path for relevance / reliability / newest and gives a stable cursor:
  the cursor is the base64url JSON of the last item's sort key, so inserts never duplicate rows
  across pages. P2 hybrid search degrades to keyword search if the gateway is unavailable.
- **Policy evaluate** takes `pg_advisory_xact_lock(hashtextextended(installation_id, 0))` and
  counts `ok`, `reserved` and `in_doubt` rows for today's local day (`am_policy.day_bounds`).
  A tool missing from the catalog is evaluated as a medium-risk side-effect tool with the
  request's `monetary_fact`.
- **Certification** runs inside one `certify_version` job (concurrency `AM_CERT_CONCURRENCY`).
  Trials use installations with `purpose='certification'` in the certification tenant; their
  config is the scenario config merged over the ready-to-use defaults. Input requests are
  auto-answered by `human.answers` (`key_pattern` fnmatch, or `kind` + `tool` matching the
  `policy:<tool>:` key prefix); `unanswered: expire` expires a request after 1 s. Trial
  workspaces are deleted and installations soft-deleted after the report. The trial timeout is
  `active_timeout_s + 120 s`.
- **Approval emails** are sent to every user of the tenant (notification preferences are P3) and
  never for certification installations.
- **Knowledge chunking**: chunk bodies are ≤ 699 characters so that the 100-character overlap
  prefix plus a newline keeps every chunk ≤ 800 characters.

## Workarounds until teammates' contracts land

| Marker | Dependency | Behaviour now | Remove when |
|---|---|---|---|
| `WORKAROUND(pre-P1-SP-00)` in `services/catalog_tools.py` | `am_contracts.tools.load_tool_catalog`, `contracts/tools/tool-catalog.yaml` (SP) | reads the YAML directly; missing file → empty catalog + warning | the loader exists (it is used automatically) |
| `WORKAROUND(pre-P1-NG-01)` in `services/manifest.py` | `am_manifest.parse_manifest/validate_manifest/derive_capabilities` (NG) | built-in validator: defaults of 07 §1.1 + the checks control-api relies on | `am_manifest` exports the I-13 functions (used automatically) |
| `WORKAROUND(pre-P1-NG-04)` in `work/evaluation.py` | `agentmkt_testkit.assertions.evaluate_scenario` (NG) | built-in evaluator of the 07 §6.1 assertion semantics | the test kit exports it (used automatically) |

The tests use a fixture catalog in `tests/fixtures/tool-catalog.yaml` in the 05 §6.1 format.
