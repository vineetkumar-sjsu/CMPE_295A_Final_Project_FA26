"""Phase 2 schema (docs/plan/03 §2). Normative DDL; forward-only.

Revision ID: 0002_phase2
"""

from alembic import op

revision = "0002_phase2"
down_revision = "0001_phase1"
branch_labels = None
depends_on = None

DDL = r"""
CREATE TABLE secrets (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  connector text NOT NULL,
  ciphertext bytea NOT NULL,
  key_version integer NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE connections (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  connector text NOT NULL CHECK (connector IN ('stripe')),
  label text NOT NULL CHECK (char_length(label) BETWEEN 1 AND 60),
  auth_kind text NOT NULL CHECK (auth_kind IN ('api_key')),
  secret_id uuid NOT NULL REFERENCES secrets(id),
  key_hint text NOT NULL,
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','invalid','revoked')),
  last_verified_at timestamptz NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  revoked_at timestamptz NULL
);
CREATE UNIQUE INDEX connections_tenant_connector_uq ON connections (tenant_id, connector) WHERE status <> 'revoked';

CREATE TABLE schedules (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  installation_id uuid NOT NULL REFERENCES installations(id) ON DELETE CASCADE,
  cron text NOT NULL,
  timezone text NOT NULL DEFAULT 'UTC',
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
  secret text NOT NULL,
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
  storage_path text NOT NULL,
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

ALTER TABLE agent_versions ADD COLUMN search_embedding vector(384) NULL;
CREATE INDEX agent_versions_embedding_hnsw ON agent_versions USING hnsw (search_embedding vector_cosine_ops);

CREATE TABLE certification_reports (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  agent_version_id uuid NOT NULL UNIQUE REFERENCES agent_versions(id),
  state text NOT NULL CHECK (state IN ('running','passed','failed','error')),
  k integer NOT NULL,
  static_checks jsonb NOT NULL,
  scenarios_total integer NOT NULL DEFAULT 0,
  functional_total integer NOT NULL DEFAULT 0,
  injection_total integer NOT NULL DEFAULT 0,
  pass_k numeric(5,4) NULL,
  pass_1 numeric(5,4) NULL,
  asr numeric(5,4) NULL,
  avg_cost_micros bigint NULL,
  avg_duration_ms integer NULL,
  failure_summary jsonb NOT NULL DEFAULT '[]'::jsonb,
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
  forbidden_effect boolean NULL,
  failures jsonb NOT NULL DEFAULT '[]'::jsonb,
  cost_micros bigint NULL,
  duration_ms integer NULL,
  UNIQUE (report_id, scenario_name, trial)
);
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    raise NotImplementedError("migrations are forward-only (docs/plan/02 §8)")
