-- integrations: external bindings, webhook events, idempotent ingestion
-- events and source cursors.

CREATE TABLE integrations.external_bindings (
    binding_id text PRIMARY KEY,
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    provider text NOT NULL CHECK (provider IN ('XPLAN', 'GITLAB', 'GITHUB', 'RAILWAY', 'TEMPORAL', 'FILESYSTEM', 'OTHER')),
    binding_key text NOT NULL,
    external_ref text NOT NULL,
    direction text NOT NULL CHECK (direction IN ('INBOUND', 'OUTBOUND', 'BIDIRECTIONAL')),
    enabled boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT external_bindings_unique UNIQUE (provider, binding_key),
    CONSTRAINT external_bindings_ref_not_blank CHECK (length(btrim(external_ref)) > 0)
);

CREATE INDEX external_bindings_project_idx ON integrations.external_bindings (project_id);

CREATE TABLE integrations.webhook_events (
    webhook_event_id text PRIMARY KEY,
    provider text NOT NULL,
    delivery_id text NOT NULL,
    event_type text NOT NULL,
    payload_sha256 text NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    status text NOT NULL CHECK (status IN ('RECEIVED', 'PROCESSED', 'FAILED', 'IGNORED')),
    received_at timestamptz NOT NULL DEFAULT now(),
    processed_at timestamptz,
    CONSTRAINT webhook_events_dedupe UNIQUE (provider, delivery_id),
    CONSTRAINT webhook_events_processed_at CHECK ((status = 'PROCESSED' AND processed_at IS NOT NULL) OR status <> 'PROCESSED')
);

CREATE TABLE integrations.ingestion_events (
    event_id text PRIMARY KEY,
    source_kind text NOT NULL CHECK (source_kind IN (
        'OPENCODE', 'CODEX', 'GIT', 'XPLAN', 'GITLAB', 'GITHUB',
        'FACTORY', 'HARNESS2', 'DOCUMENT_WORKER', 'QUALITY_RECEIPT', 'FILESYSTEM'
    )),
    source_event_id text NOT NULL,
    idempotency_key text NOT NULL UNIQUE,
    project_id text REFERENCES core.projects (project_id) ON DELETE SET NULL,
    payload_sha256 text NOT NULL CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
    status text NOT NULL CHECK (status IN ('INGESTED', 'SKIPPED', 'FAILED')),
    observed_at timestamptz NOT NULL,
    processed_at timestamptz,
    CONSTRAINT ingestion_events_dedupe UNIQUE (source_kind, source_event_id),
    CONSTRAINT ingestion_events_key_not_blank CHECK (length(btrim(idempotency_key)) > 0)
);

CREATE INDEX ingestion_events_project_idx ON integrations.ingestion_events (project_id, observed_at DESC);

CREATE TABLE integrations.ingestion_cursors (
    cursor_id text PRIMARY KEY,
    source_kind text NOT NULL,
    cursor_key text NOT NULL,
    watermark_at timestamptz,
    last_event_id text REFERENCES integrations.ingestion_events (event_id) ON DELETE SET NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ingestion_cursors_unique UNIQUE (source_kind, cursor_key)
);

CREATE VIEW integrations.v_analytics_cursor_health AS
SELECT cursor_id, source_kind, cursor_key, watermark_at, last_event_id, updated_at
FROM integrations.ingestion_cursors;
