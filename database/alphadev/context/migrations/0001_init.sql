-- context: execution checkpoints, context snapshots and git observation cursors.

CREATE TABLE context.checkpoints (
    checkpoint_id text PRIMARY KEY,
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    repository_id text REFERENCES core.repositories (repository_id) ON DELETE SET NULL,
    run_id text REFERENCES factory.runs (run_id) ON DELETE SET NULL,
    session_id text REFERENCES factory.sessions (session_id) ON DELETE SET NULL,
    checkpoint_key text NOT NULL,
    branch text,
    head_sha text CHECK (head_sha IS NULL OR head_sha ~ '^[0-9a-f]{40}$'),
    worktree_ref text,
    status text NOT NULL CHECK (status IN ('CREATED', 'RESTORED', 'FAILED', 'UNKNOWN')),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT checkpoints_run_key_unique UNIQUE NULLS NOT DISTINCT (run_id, checkpoint_key),
    CONSTRAINT checkpoints_key_not_blank CHECK (length(btrim(checkpoint_key)) > 0)
);

CREATE TABLE context.context_snapshots (
    snapshot_id text PRIMARY KEY,
    snapshot_key text NOT NULL UNIQUE,
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    task_ref_id text REFERENCES core.external_task_refs (task_ref_id) ON DELETE SET NULL,
    run_id text REFERENCES factory.runs (run_id) ON DELETE SET NULL,
    session_id text REFERENCES factory.sessions (session_id) ON DELETE SET NULL,
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    byte_size bigint NOT NULL CHECK (byte_size >= 0),
    source_count integer NOT NULL DEFAULT 0 CHECK (source_count >= 0),
    sources_json jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(sources_json) = 'array'),
    freshness text NOT NULL CHECK (freshness IN ('CURRENT', 'STALE', 'UNKNOWN')),
    captured_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT context_snapshots_key_not_blank CHECK (length(btrim(snapshot_key)) > 0)
);

CREATE TABLE context.git_cursors (
    cursor_id text PRIMARY KEY,
    repository_id text NOT NULL REFERENCES core.repositories (repository_id) ON DELETE CASCADE,
    ref_name text NOT NULL,
    observed_sha text NOT NULL CHECK (observed_sha ~ '^[0-9a-f]{40}$'),
    previous_sha text CHECK (previous_sha IS NULL OR previous_sha ~ '^[0-9a-f]{40}$'),
    source text NOT NULL CHECK (source IN ('GIT', 'GITLAB', 'GITHUB', 'SNAPSHOT')),
    observed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT git_cursors_unique UNIQUE (repository_id, ref_name, observed_sha)
);

CREATE INDEX git_cursors_repo_ref_idx ON context.git_cursors (repository_id, ref_name, observed_at DESC);

CREATE VIEW context.v_analytics_checkpoints AS
SELECT checkpoint_id, project_id, repository_id, run_id, session_id,
       checkpoint_key, status, created_at
FROM context.checkpoints;

CREATE VIEW context.v_analytics_snapshots AS
SELECT snapshot_id, snapshot_key, project_id, task_ref_id, run_id, session_id,
       content_sha256, byte_size, source_count, freshness, captured_at
FROM context.context_snapshots;
