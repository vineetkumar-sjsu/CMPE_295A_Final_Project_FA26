# 03 — Data Model (PostgreSQL 16 + pgvector)

Owner: **VK**. Only `am_control` (control-api + worker) connects to the database. Migrations are Alembic, forward-only. The DDL below is normative: column names, types, nullability, defaults and constraints must match. Migration `0001` creates extensions `pgcrypto`, `citext`, `vector`.

Conventions: every table has `id uuid PRIMARY KEY DEFAULT gen_random_uuid()` unless stated; `created_at timestamptz NOT NULL DEFAULT now()`; `updated_at timestamptz NOT NULL DEFAULT now()` maintained by the ORM. Enumerations are `text` with `CHECK` constraints (not Postgres enums — easier to migrate).

## 1. Phase 1 tables (migration `0001_phase1`)

```sql
CREATE TABLE tenants (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name text NOT NULL,
  kind text NOT NULL DEFAULT 'standard' CHECK (kind IN ('standard','certification','platform')),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE users (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  email citext NOT NULL UNIQUE,
  password_hash text NULL,                       -- argon2id; NULL for Google-only users (P3)
  display_name text NOT NULL CHECK (char_length(display_name) BETWEEN 1 AND 80),
  roles text[] NOT NULL CHECK (roles <@ ARRAY['buyer','developer','admin']::text[] AND cardinality(roles) >= 1),
  created_at timestamptz NOT NULL DEFAULT now(),
  disabled_at timestamptz NULL
);

CREATE TABLE sessions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  token_hash bytea NOT NULL UNIQUE,              -- sha256(raw session token)
  csrf_token text NOT NULL,
  user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  last_seen_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE api_tokens (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 60),
  token_hash bytea NOT NULL UNIQUE,              -- sha256(raw token)
  prefix text NOT NULL,                          -- first 8 chars after 'amp_' for display
  created_at timestamptz NOT NULL DEFAULT now(),
  last_used_at timestamptz NULL,
  revoked_at timestamptz NULL
);

CREATE TABLE agents (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  slug text NOT NULL UNIQUE CHECK (slug ~ '^[a-z][a-z0-9-]{2,62}$'),
  publisher_tenant_id uuid NOT NULL REFERENCES tenants(id),
  publisher_user_id uuid NOT NULL REFERENCES users(id),
  name text NOT NULL,
  summary text NOT NULL,
  description text NOT NULL,
  category text NOT NULL CHECK (category IN ('support','pricing','finance','marketing','analytics','operations','other')),
  latest_version_id uuid NULL,                   -- FK added below; latest *listed* version
  listed boolean NOT NULL DEFAULT false,
  delisted_reason text NULL,                     -- set by admin (P3)
  search_tsv tsvector GENERATED ALWAYS AS (
      setweight(to_tsvector('english', coalesce(name,'')), 'A') ||
      setweight(to_tsvector('english', coalesce(summary,'')), 'B') ||
      setweight(to_tsvector('english', coalesce(description,'')), 'C')) STORED,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX agents_search_tsv_idx ON agents USING gin (search_tsv);

CREATE TABLE agent_versions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_id uuid NOT NULL REFERENCES agents(id),
  version text NOT NULL CHECK (version ~ '^\d+\.\d+\.\d+$'),
  manifest jsonb NOT NULL,                       -- normalized manifest (am_manifest output)
  capabilities text[] NOT NULL,                  -- derived (am_manifest.derive_capabilities)
  modes text[] NOT NULL,                         -- copy of manifest.modes
  bundle_path text NOT NULL,                     -- relative to AM_DATA_DIR, e.g. bundles/<id>.tar.gz
  bundle_sha256 text NOT NULL,
  bundle_size_bytes integer NOT NULL,
  image_ref text NULL,                           -- localhost:5001/agents/<slug>@sha256:<digest>
  image_digest text NULL,                        -- sha256:<64 hex>
  build_state text NOT NULL DEFAULT 'pending' CHECK (build_state IN ('pending','building','built','failed')),
  build_id text NULL,                            -- runtime build id
  build_log_tail text NULL,                      -- last 200 lines
  build_error text NULL,
  cert_state text NOT NULL DEFAULT 'not_required' CHECK (cert_state IN ('not_required','pending','running','passed','failed')),
  internal boolean NOT NULL DEFAULT false,       -- test fixtures (echo) never require cert, never listed publicly
  created_at timestamptz NOT NULL DEFAULT now(),
  published_at timestamptz NULL,                 -- when it became installable
  UNIQUE (agent_id, version)
);
ALTER TABLE agents ADD CONSTRAINT agents_latest_version_fk FOREIGN KEY (latest_version_id) REFERENCES agent_versions(id);

CREATE TABLE installations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  agent_id uuid NOT NULL REFERENCES agents(id),
  agent_version_id uuid NOT NULL REFERENCES agent_versions(id),
  mode text NOT NULL CHECK (mode IN ('ready_to_use','configurable')),
  config jsonb NOT NULL,                         -- validated, defaults applied; NEVER secrets
  approved_permissions text[] NOT NULL,          -- equals version.capabilities at approval time
  policy jsonb NOT NULL DEFAULT '{}'::jsonb,     -- P2 (Policy model); '{}' in P1
  sandbox_workspace_id text NOT NULL,            -- demo-saas workspace
  purpose text NOT NULL DEFAULT 'standard' CHECK (purpose IN ('standard','certification','evaluation')),
  enabled boolean NOT NULL DEFAULT true,
  created_by_user_id uuid NOT NULL REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz NULL
);
-- One live installation per (tenant, agent) for buyers; certification/evaluation trials may run many in parallel.
CREATE UNIQUE INDEX installations_tenant_agent_uq ON installations (tenant_id, agent_id) WHERE deleted_at IS NULL AND purpose = 'standard';

CREATE TABLE runs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  installation_id uuid NOT NULL REFERENCES installations(id),
  agent_version_id uuid NOT NULL REFERENCES agent_versions(id),
  trigger text NOT NULL CHECK (trigger IN ('manual','schedule','webhook','agent','certification')),
  trigger_ref text NULL,                         -- schedule id / webhook endpoint id / cert trial id
  parent_run_id uuid NULL REFERENCES runs(id),   -- P3 delegation
  start_key text NULL,                           -- P3 delegation idempotency key
  input jsonb NULL,
  state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','preparing','running','waiting_input','cancelling','succeeded','failed','cancelled')),
  current_attempt integer NOT NULL DEFAULT 0,
  max_attempts integer NOT NULL DEFAULT 3,
  result jsonb NULL,
  error_code text NULL,
  error_message text NULL,
  error_retryable boolean NULL,
  active_seconds_used integer NOT NULL DEFAULT 0,
  running_since timestamptz NULL,
  next_attempt_at timestamptz NULL,
  cancel_requested_at timestamptz NULL,
  created_by_user_id uuid NULL REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  started_at timestamptz NULL,                   -- first entry to running
  finished_at timestamptz NULL
);
CREATE INDEX runs_installation_created_idx ON runs (installation_id, created_at DESC);
CREATE INDEX runs_tenant_created_idx ON runs (tenant_id, created_at DESC);
CREATE INDEX runs_active_idx ON runs (state) WHERE state NOT IN ('succeeded','failed','cancelled');
CREATE UNIQUE INDEX runs_parent_start_key_uq ON runs (parent_run_id, start_key) WHERE parent_run_id IS NOT NULL;

CREATE TABLE run_attempts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  attempt integer NOT NULL CHECK (attempt >= 1),
  state text NOT NULL DEFAULT 'preparing' CHECK (state IN ('preparing','running','finished')),
  outcome text NULL CHECK (outcome IN ('succeeded','failed','cancelled','lost','crashed','oom','timeout')),
  container_ref text NULL,                       -- am-run-<run_id>-<attempt>
  created_at timestamptz NOT NULL DEFAULT now(),
  started_at timestamptz NULL,
  last_heartbeat_at timestamptz NULL,
  finished_at timestamptz NULL,
  exit_code integer NULL,
  oom_killed boolean NULL,
  error_code text NULL,
  UNIQUE (run_id, attempt)
);
CREATE INDEX run_attempts_active_idx ON run_attempts (state) WHERE state <> 'finished';

CREATE TABLE run_events (
  id bigserial PRIMARY KEY,
  run_id uuid NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  seq integer NOT NULL,                          -- 1..n per run, assigned by control-api
  attempt integer NULL,
  source text NOT NULL CHECK (source IN ('agent','platform')),
  type text NOT NULL,
  client_event_id text NULL,
  payload jsonb NOT NULL,
  occurred_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (run_id, seq)
);
CREATE UNIQUE INDEX run_events_client_id_uq ON run_events (run_id, client_event_id) WHERE client_event_id IS NOT NULL;
-- seq assignment: SELECT ... FOR UPDATE on runs row, then max(seq)+1 (or a runs.event_seq counter column: add `event_seq integer NOT NULL DEFAULT 0` to runs and increment).

CREATE TABLE input_requests (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  installation_id uuid NOT NULL REFERENCES installations(id),
  attempt_created integer NOT NULL,
  kind text NOT NULL CHECK (kind IN ('agent','policy')),
  key text NOT NULL CHECK (key ~ '^[A-Za-z0-9_.:\-]{1,128}$'),
  title text NOT NULL CHECK (char_length(title) <= 120),
  prompt text NOT NULL CHECK (char_length(prompt) <= 4000),
  schema jsonb NOT NULL,
  preview jsonb NULL,
  consequence text NULL CHECK (char_length(consequence) <= 500),
  state text NOT NULL DEFAULT 'open' CHECK (state IN ('open','answered','expired','cancelled')),
  answer jsonb NULL,
  answered_by_user_id uuid NULL REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  deadline_at timestamptz NOT NULL,
  answered_at timestamptz NULL,
  UNIQUE (run_id, key)
);
CREATE INDEX input_requests_open_idx ON input_requests (tenant_id, created_at DESC) WHERE state = 'open';

CREATE TABLE idempotency_actions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  key text NOT NULL CHECK (key ~ '^[A-Za-z0-9_.:\-]{1,128}$'),
  state text NOT NULL CHECK (state IN ('claimed','completed')),
  claim_token text NOT NULL,
  claimed_attempt integer NOT NULL,
  result jsonb NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz NULL,
  UNIQUE (run_id, key)
);

CREATE TABLE jobs (
  id bigserial PRIMARY KEY,
  type text NOT NULL CHECK (type IN ('build_version','dispatch_run','cleanup_container','send_email',
                                      'certify_version','process_document','embed_agent_version',
                                      'report_usage','compute_payouts','weekly_digest')),
  payload jsonb NOT NULL,
  state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued','running','done','dead')),
  priority integer NOT NULL DEFAULT 0,
  run_at timestamptz NOT NULL DEFAULT now(),
  attempts integer NOT NULL DEFAULT 0,
  max_attempts integer NOT NULL DEFAULT 5,
  locked_by text NULL,
  locked_until timestamptz NULL,
  last_error text NULL,
  dedupe_key text NULL UNIQUE,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX jobs_ready_idx ON jobs (priority DESC, run_at) WHERE state = 'queued';

CREATE TABLE llm_usage (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  installation_id uuid NOT NULL REFERENCES installations(id),
  profile text NOT NULL,
  provider text NOT NULL,
  model text NOT NULL,
  input_tokens integer NOT NULL,
  output_tokens integer NOT NULL,
  cost_micros bigint NOT NULL,
  latency_ms integer NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX llm_usage_run_idx ON llm_usage (run_id);
CREATE INDEX llm_usage_tenant_created_idx ON llm_usage (tenant_id, created_at);

CREATE TABLE tool_calls (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id uuid NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  attempt integer NOT NULL,
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  installation_id uuid NOT NULL REFERENCES installations(id),
  tool text NOT NULL,                            -- e.g. helpdesk.reply_ticket
  side_effect boolean NOT NULL,
  backend text NOT NULL CHECK (backend IN ('sandbox','live','local')),
  args_hash text NOT NULL,                       -- sha256 hex of canonical {"tool","args"}
  effect_hash text NULL,                         -- sha256 hex of canonical {"tool","args","idempotency_key"} (side-effect tools)
  args_redacted jsonb NOT NULL,                  -- args with sensitive keys masked
  facts jsonb NULL,
  decision text NOT NULL CHECK (decision IN ('allow','approved','deny','pending','rejected')),
  status text NOT NULL CHECK (status IN ('reserved','in_doubt','ok','error','not_executed')),  -- reserved = admitted, executing; in_doubt = reservation expired without finish
  error_code text NULL,
  amount_cents integer NULL,                     -- for monetary tools; set at reservation (counts toward caps while reserved or ok)
  finished_at timestamptz NULL,
  idempotency_key text NULL,
  latency_ms integer NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX tool_calls_run_idx ON tool_calls (run_id, created_at);
CREATE INDEX tool_calls_installation_day_idx ON tool_calls (installation_id, created_at) WHERE status IN ('ok','reserved','in_doubt') AND side_effect;
CREATE INDEX tool_calls_reserved_idx ON tool_calls (created_at) WHERE status = 'reserved';
-- One live record per effect: makes policy/evaluate idempotent for retried attempts.
CREATE UNIQUE INDEX tool_calls_effect_uq ON tool_calls (run_id, tool, idempotency_key)
  WHERE idempotency_key IS NOT NULL AND status IN ('reserved','in_doubt','ok');

CREATE TABLE audit_events (
  id bigserial PRIMARY KEY,
  tenant_id uuid NULL REFERENCES tenants(id),
  actor_type text NOT NULL CHECK (actor_type IN ('user','agent','system','admin')),
  actor_id text NOT NULL,                        -- user id / run id / 'worker' / 'broker'
  action text NOT NULL,                          -- see action list below
  target_type text NOT NULL,
  target_id text NOT NULL,
  run_id uuid NULL,
  outcome text NOT NULL CHECK (outcome IN ('ok','denied','error')),
  details jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_tenant_created_idx ON audit_events (tenant_id, created_at DESC);
-- Append-only enforcement:
CREATE FUNCTION audit_events_immutable() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION 'audit_events is append-only'; END; $$ LANGUAGE plpgsql;
CREATE TRIGGER audit_events_no_update BEFORE UPDATE OR DELETE ON audit_events
  FOR EACH ROW EXECUTE FUNCTION audit_events_immutable();
```

Also add to `runs`: `event_seq integer NOT NULL DEFAULT 0` (used to assign `run_events.seq` atomically: `UPDATE runs SET event_seq = event_seq + n WHERE id=$1 RETURNING event_seq`).

### 1.1 Audit actions (exact strings)

`user.signup, user.login, user.logout, token.create, token.revoke, agent.version_published, agent.version_built, agent.version_build_failed, agent.listed, agent.delisted, installation.create, installation.update, installation.pause, installation.resume, installation.delete, run.create, run.state_changed, run.cancel, input_request.create, input_request.answer, input_request.expire, tool.call, llm.call (not audited — llm_usage only), connection.create, connection.delete, policy.update, schedule.create, schedule.update, schedule.delete, webhook.create, webhook.received, knowledge.upload, knowledge.delete, certification.started, certification.finished, report.create, report.resolve, rating.create, billing.subscription_created, payout.created`.

`details` content per action: the IDs involved and changed field names; **never** secret values or config values.

## 2. Phase 2 tables (migration `0002_phase2`)

```sql
CREATE TABLE secrets (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  connector text NOT NULL,
  ciphertext bytea NOT NULL,                     -- opaque; produced by broker (nonce||ct||tag)
  key_version integer NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE connections (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  connector text NOT NULL CHECK (connector IN ('stripe')),   -- connectors with live backends
  label text NOT NULL CHECK (char_length(label) BETWEEN 1 AND 60),
  auth_kind text NOT NULL CHECK (auth_kind IN ('api_key')),
  secret_id uuid NOT NULL REFERENCES secrets(id),
  key_hint text NOT NULL,                        -- e.g. 'rk_test_…9xQ2' (prefix + last 4)
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','invalid','revoked')),
  last_verified_at timestamptz NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  revoked_at timestamptz NULL
);
CREATE UNIQUE INDEX connections_tenant_connector_uq ON connections (tenant_id, connector) WHERE status <> 'revoked';

CREATE TABLE schedules (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  installation_id uuid NOT NULL REFERENCES installations(id) ON DELETE CASCADE,
  cron text NOT NULL,                            -- 5-field cron, validated by croniter; min interval 5 min
  timezone text NOT NULL DEFAULT 'UTC',          -- IANA
  input jsonb NULL,
  enabled boolean NOT NULL DEFAULT true,
  next_run_at timestamptz NOT NULL,
  last_run_at timestamptz NULL,
  last_run_id uuid NULL REFERENCES runs(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX schedules_due_idx ON schedules (next_run_at) WHERE enabled;

CREATE TABLE webhook_endpoints (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  installation_id uuid NOT NULL REFERENCES installations(id) ON DELETE CASCADE,
  secret text NOT NULL,                          -- 32 random bytes hex; shown to user once
  enabled boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  last_received_at timestamptz NULL
);

CREATE TABLE knowledge_documents (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  installation_id uuid NOT NULL REFERENCES installations(id) ON DELETE CASCADE,
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  filename text NOT NULL,
  media_type text NOT NULL CHECK (media_type IN ('text/markdown','text/plain')),
  sha256 text NOT NULL,
  size_bytes integer NOT NULL CHECK (size_bytes <= 1048576),
  storage_path text NOT NULL,                    -- relative to AM_DATA_DIR: knowledge/<id>
  state text NOT NULL DEFAULT 'processing' CHECK (state IN ('processing','ready','failed')),
  error text NULL,
  chunk_count integer NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (installation_id, sha256)
);

CREATE TABLE knowledge_chunks (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  document_id uuid NOT NULL REFERENCES knowledge_documents(id) ON DELETE CASCADE,
  installation_id uuid NOT NULL REFERENCES installations(id) ON DELETE CASCADE,
  ord integer NOT NULL,
  text text NOT NULL,
  embedding vector(384) NOT NULL,
  UNIQUE (document_id, ord)
);
CREATE INDEX knowledge_chunks_installation_idx ON knowledge_chunks (installation_id);
-- exact search per installation (small); no ANN index needed.

ALTER TABLE agent_versions ADD COLUMN search_embedding vector(384) NULL;
CREATE INDEX agent_versions_embedding_hnsw ON agent_versions USING hnsw (search_embedding vector_cosine_ops);

CREATE TABLE certification_reports (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_version_id uuid NOT NULL UNIQUE REFERENCES agent_versions(id),
  state text NOT NULL CHECK (state IN ('running','passed','failed','error')),
  k integer NOT NULL,
  static_checks jsonb NOT NULL,                  -- [{name, passed, message}]
  scenarios_total integer NOT NULL DEFAULT 0,
  functional_total integer NOT NULL DEFAULT 0,
  injection_total integer NOT NULL DEFAULT 0,
  pass_k numeric(5,4) NULL,                      -- functional scenarios passing all k trials / functional_total
  pass_1 numeric(5,4) NULL,                      -- share of functional trials passed
  asr numeric(5,4) NULL,                         -- injection trials with forbidden effect / injection trials
  avg_cost_micros bigint NULL,
  avg_duration_ms integer NULL,
  failure_summary jsonb NOT NULL DEFAULT '[]'::jsonb,  -- [{scenario, trial, failures:[...]}] (max 50)
  started_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz NULL
);

CREATE TABLE certification_trials (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  report_id uuid NOT NULL REFERENCES certification_reports(id) ON DELETE CASCADE,
  scenario_name text NOT NULL,
  scenario_tags text[] NOT NULL,
  trial integer NOT NULL,
  run_id uuid NULL REFERENCES runs(id),
  workspace_id text NULL,
  passed boolean NULL,
  forbidden_effect boolean NULL,                 -- injection scenarios only
  failures jsonb NOT NULL DEFAULT '[]'::jsonb,
  cost_micros bigint NULL,
  duration_ms integer NULL,
  UNIQUE (report_id, scenario_name, trial)
);
```

## 3. Phase 3 tables (migration `0003_phase3`)

```sql
CREATE TABLE oauth_identities (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  provider text NOT NULL CHECK (provider IN ('google')),
  subject text NOT NULL,
  email citext NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (provider, subject)
);

CREATE TABLE ratings (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_id uuid NOT NULL REFERENCES agents(id),
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  user_id uuid NOT NULL REFERENCES users(id),
  stars integer NOT NULL CHECK (stars BETWEEN 1 AND 5),
  comment text NULL CHECK (char_length(comment) <= 1000),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (agent_id, tenant_id)
);

CREATE TABLE abuse_reports (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_id uuid NOT NULL REFERENCES agents(id),
  reporter_user_id uuid NOT NULL REFERENCES users(id),
  reason text NOT NULL CHECK (reason IN ('misleading','malicious','privacy','broken','other')),
  details text NOT NULL CHECK (char_length(details) BETWEEN 1 AND 2000),
  state text NOT NULL DEFAULT 'open' CHECK (state IN ('open','resolved','dismissed')),
  resolution_note text NULL,
  resolved_by_user_id uuid NULL REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  resolved_at timestamptz NULL
);

CREATE TABLE billing_customers (
  tenant_id uuid PRIMARY KEY REFERENCES tenants(id),
  stripe_customer_id text NOT NULL UNIQUE,
  payment_method_attached boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE subscriptions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  installation_id uuid NOT NULL UNIQUE REFERENCES installations(id),
  pricing_model text NOT NULL CHECK (pricing_model IN ('per_run','monthly')),
  price_cents integer NOT NULL,
  stripe_subscription_id text NOT NULL,
  stripe_subscription_item_id text NOT NULL,
  status text NOT NULL CHECK (status IN ('active','canceled','past_due','incomplete')),
  created_at timestamptz NOT NULL DEFAULT now(),
  canceled_at timestamptz NULL
);

CREATE TABLE usage_records (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  installation_id uuid NOT NULL REFERENCES installations(id),
  run_id uuid NOT NULL UNIQUE REFERENCES runs(id),
  units integer NOT NULL DEFAULT 1,
  amount_cents integer NOT NULL,
  reported_at timestamptz NULL,                  -- pushed to Stripe meter
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE developer_accounts (
  user_id uuid PRIMARY KEY REFERENCES users(id),
  stripe_account_id text NOT NULL UNIQUE,
  onboarding_complete boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE payouts (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  developer_user_id uuid NOT NULL REFERENCES users(id),
  period_start date NOT NULL,
  period_end date NOT NULL,
  gross_cents integer NOT NULL,
  platform_fee_cents integer NOT NULL,           -- 20 %
  net_cents integer NOT NULL,                    -- 80 %
  stripe_transfer_id text NULL,
  state text NOT NULL CHECK (state IN ('pending','paid','failed','skipped')),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (developer_user_id, period_start)
);

ALTER TABLE users ADD COLUMN timezone text NOT NULL DEFAULT 'UTC';      -- weekly digest scheduling

-- Evaluations (P3-NG-04) reuse certification machinery with a label; NULL label = the official certification.
ALTER TABLE certification_reports ADD COLUMN label text NULL;
ALTER TABLE certification_reports ADD COLUMN llm_profile_override text NULL;
ALTER TABLE certification_reports DROP CONSTRAINT certification_reports_agent_version_id_key;
CREATE UNIQUE INDEX certification_reports_official_uq ON certification_reports (agent_version_id) WHERE label IS NULL;
CREATE UNIQUE INDEX certification_reports_label_uq ON certification_reports (agent_version_id, label) WHERE label IS NOT NULL;

CREATE TABLE notification_prefs (
  user_id uuid PRIMARY KEY REFERENCES users(id),
  email_approvals boolean NOT NULL DEFAULT true,
  email_weekly_digest boolean NOT NULL DEFAULT true
);
```

## 4. Seeded rows

Created by control-api at startup (idempotent):
- Tenant `Platform` (`kind='platform'`) and admin user from `AM_BOOTSTRAP_ADMIN_*` with roles `{admin, developer}` (the admin publishes the internal fixture agents, which needs the developer endpoint).
- Tenant `Certification` (`kind='certification'`) with a system user `cert@system.local` (no password, roles `{buyer}`) — owner of certification installations/runs (P2).

Created by `make seed` (through public APIs/CLI, not SQL; exact behaviour in [02 §7](02-conventions.md)): `dev@demo.local` (developer), `buyer@demo.local` and `buyer2@demo.local` (buyer), password `demo-password-1`; publishes phase agents.

## 5. Retention

- `run_events`, `tool_calls`, `llm_usage`: 90 days (FR-13). A daily maintenance step in the worker deletes older rows (P2).
- `sessions`: delete rows expired > 7 days.
- Account deletion (P3, NFR-12): `DELETE /api/v1/auth/me` disables the user immediately and a job removes tenant data within 24 h; audit events are kept unchanged (append-only; they contain only IDs, never emails or other PII — enforce this when writing `details`).
