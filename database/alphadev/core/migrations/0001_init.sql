-- core: project and repository identity plus read-only external X-Plan refs.
-- X-Plan remains the task/backlog authority; no writable task lifecycle lives here.

CREATE TABLE core.projects (
    project_id text PRIMARY KEY,
    project_key text NOT NULL UNIQUE,
    name text NOT NULL,
    status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'PAUSED', 'ARCHIVED', 'UNKNOWN')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT projects_project_id_format CHECK (project_id ~ '^[a-z0-9][a-z0-9._-]{0,63}$'),
    CONSTRAINT projects_project_key_not_blank CHECK (length(btrim(project_key)) > 0),
    CONSTRAINT projects_name_not_blank CHECK (length(btrim(name)) > 0)
);

CREATE INDEX projects_status_idx ON core.projects (status);

CREATE TABLE core.repositories (
    repository_id text PRIMARY KEY,
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    provider text NOT NULL CHECK (provider IN ('GITLAB', 'GITHUB', 'LOCAL', 'OTHER')),
    external_id text,
    full_path text NOT NULL,
    default_branch text,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT repositories_path_not_blank CHECK (length(btrim(full_path)) > 0),
    CONSTRAINT repositories_provider_path_unique UNIQUE (provider, full_path)
);

CREATE INDEX repositories_project_idx ON core.repositories (project_id);

-- Stable references only: external task identity/URL/observation timestamp.
-- No board column, assignee, backlog ordering or writable task state is stored.
CREATE TABLE core.external_task_refs (
    task_ref_id text PRIMARY KEY,
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    provider text NOT NULL DEFAULT 'xplan' CHECK (provider IN ('xplan')),
    workspace_key text NOT NULL,
    project_key text NOT NULL,
    external_task_id text,
    identifier text,
    board_ref text,
    observed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT external_task_refs_identity_present CHECK (external_task_id IS NOT NULL OR identifier IS NOT NULL),
    CONSTRAINT external_task_refs_unique UNIQUE NULLS NOT DISTINCT (provider, workspace_key, project_key, external_task_id, identifier)
);

CREATE INDEX external_task_refs_project_idx ON core.external_task_refs (project_id);

CREATE VIEW core.v_analytics_projects AS
SELECT project_id, project_key, name, status, updated_at
FROM core.projects;

CREATE VIEW core.v_analytics_task_refs AS
SELECT task_ref_id, project_id, provider, workspace_key, project_key,
       external_task_id, identifier, observed_at
FROM core.external_task_refs;
