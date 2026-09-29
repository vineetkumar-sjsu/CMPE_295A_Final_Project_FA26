"""Phase 1 schema (docs/plan/03 §1). Normative DDL; forward-only.

Revision ID: 0001_phase1
"""

from alembic import op

revision = "0001_phase1"
down_revision = None
branch_labels = None
depends_on = None

DDL = r"""
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS vector;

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
  password_hash text NULL,
  display_name text NOT NULL CHECK (char_length(display_name) BETWEEN 1 AND 80),
  roles text[] NOT NULL CHECK (roles <@ ARRAY['buyer','developer','admin']::text[] AND cardinality(roles) >= 1),
  created_at timestamptz NOT NULL DEFAULT now(),
  disabled_at timestamptz NULL
);

CREATE TABLE sessions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  token_hash bytea NOT NULL UNIQUE,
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
  token_hash bytea NOT NULL UNIQUE,
  prefix text NOT NULL,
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
  latest_version_id uuid NULL,
  listed boolean NOT NULL DEFAULT false,
  delisted_reason text NULL,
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
  manifest jsonb NOT NULL,
  capabilities text[] NOT NULL,
  modes text[] NOT NULL,
  bundle_path text NOT NULL,
  bundle_sha256 text NOT NULL,
  bundle_size_bytes integer NOT NULL,
  image_ref text NULL,
  image_digest text NULL,
  build_state text NOT NULL DEFAULT 'pending' CHECK (build_state IN ('pending','building','built','failed')),
  build_id text NULL,
  build_log_tail text NULL,
  build_error text NULL,
  cert_state text NOT NULL DEFAULT 'not_required' CHECK (cert_state IN ('not_required','pending','running','passed','failed')),
  internal boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  published_at timestamptz NULL,
  UNIQUE (agent_id, version)
);
ALTER TABLE agents ADD CONSTRAINT agents_latest_version_fk FOREIGN KEY (latest_version_id) REFERENCES agent_versions(id);

CREATE TABLE installations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  agent_id uuid NOT NULL REFERENCES agents(id),
  agent_version_id uuid NOT NULL REFERENCES agent_versions(id),
  mode text NOT NULL CHECK (mode IN ('ready_to_use','configurable')),
  config jsonb NOT NULL,
  approved_permissions text[] NOT NULL,
  policy jsonb NOT NULL DEFAULT '{}'::jsonb,
  sandbox_workspace_id text NOT NULL,
  purpose text NOT NULL DEFAULT 'standard' CHECK (purpose IN ('standard','certification','evaluation')),
  enabled boolean NOT NULL DEFAULT true,
  created_by_user_id uuid NOT NULL REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  deleted_at timestamptz NULL
);
CREATE UNIQUE INDEX installations_tenant_agent_uq ON installations (tenant_id, agent_id) WHERE deleted_at IS NULL AND purpose = 'standard';

CREATE TABLE runs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  installation_id uuid NOT NULL REFERENCES installations(id),
  agent_version_id uuid NOT NULL REFERENCES agent_versions(id),
  trigger text NOT NULL CHECK (trigger IN ('manual','schedule','webhook','agent','certification')),
  trigger_ref text NULL,
  parent_run_id uuid NULL REFERENCES runs(id),
  start_key text NULL,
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
  event_seq integer NOT NULL DEFAULT 0,
  created_by_user_id uuid NULL REFERENCES users(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  started_at timestamptz NULL,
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
  container_ref text NULL,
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
  seq integer NOT NULL,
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
  tool text NOT NULL,
  side_effect boolean NOT NULL,
  backend text NOT NULL CHECK (backend IN ('sandbox','live','local')),
  args_hash text NOT NULL,
  effect_hash text NULL,
  args_redacted jsonb NOT NULL,
  facts jsonb NULL,
  decision text NOT NULL CHECK (decision IN ('allow','approved','deny','pending','rejected')),
  status text NOT NULL CHECK (status IN ('reserved','in_doubt','ok','error','not_executed')),
  error_code text NULL,
  amount_cents integer NULL,
  finished_at timestamptz NULL,
  idempotency_key text NULL,
  latency_ms integer NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX tool_calls_run_idx ON tool_calls (run_id, created_at);
CREATE INDEX tool_calls_installation_day_idx ON tool_calls (installation_id, created_at) WHERE status IN ('ok','reserved','in_doubt') AND side_effect;
CREATE INDEX tool_calls_reserved_idx ON tool_calls (created_at) WHERE status = 'reserved';
CREATE UNIQUE INDEX tool_calls_effect_uq ON tool_calls (run_id, tool, idempotency_key)
  WHERE idempotency_key IS NOT NULL AND status IN ('reserved','in_doubt','ok');

CREATE TABLE audit_events (
  id bigserial PRIMARY KEY,
  tenant_id uuid NULL REFERENCES tenants(id),
  actor_type text NOT NULL CHECK (actor_type IN ('user','agent','system','admin')),
  actor_id text NOT NULL,
  action text NOT NULL,
  target_type text NOT NULL,
  target_id text NOT NULL,
  run_id uuid NULL,
  outcome text NOT NULL CHECK (outcome IN ('ok','denied','error')),
  details jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_tenant_created_idx ON audit_events (tenant_id, created_at DESC);
CREATE FUNCTION audit_events_immutable() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION 'audit_events is append-only'; END; $$ LANGUAGE plpgsql;
CREATE TRIGGER audit_events_no_update BEFORE UPDATE OR DELETE ON audit_events
  FOR EACH ROW EXECUTE FUNCTION audit_events_immutable();
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    raise NotImplementedError("migrations are forward-only (docs/plan/02 §8)")
