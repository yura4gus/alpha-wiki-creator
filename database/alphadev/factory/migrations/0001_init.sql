-- factory: agents, roles, teams, runs, sessions, model profiles and
-- acceptance references. X-Plan task identity is referenced via core.external_task_refs.

CREATE TABLE factory.model_profiles (
    model_profile_id text PRIMARY KEY,
    provider text NOT NULL,
    model_id text NOT NULL,
    variant text,
    reasoning_profile text,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT model_profiles_identity_unique UNIQUE NULLS NOT DISTINCT (provider, model_id, variant, reasoning_profile)
);

CREATE TABLE factory.roles (
    role_key text PRIMARY KEY,
    description text NOT NULL
);

INSERT INTO factory.roles (role_key, description) VALUES
    ('operator', 'Human operator or owner'),
    ('executor', 'Implementation agent'),
    ('reviewer', 'Independent reviewer'),
    ('planner', 'Planning agent'),
    ('orchestrator', 'Workflow orchestrator'),
    ('subagent', 'Child session or subagent')
ON CONFLICT (role_key) DO NOTHING;

CREATE TABLE factory.agents (
    agent_id text PRIMARY KEY,
    project_id text REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    display_key text NOT NULL UNIQUE,
    agent_kind text NOT NULL CHECK (agent_kind IN ('HUMAN', 'AGENT', 'SERVICE')),
    status text NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'DISABLED', 'UNKNOWN')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE factory.teams (
    team_id text PRIMARY KEY,
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT teams_project_name_unique UNIQUE (project_id, name)
);

CREATE TABLE factory.team_members (
    team_id text NOT NULL REFERENCES factory.teams (team_id) ON DELETE CASCADE,
    agent_id text NOT NULL REFERENCES factory.agents (agent_id) ON DELETE CASCADE,
    role_key text NOT NULL REFERENCES factory.roles (role_key) ON DELETE RESTRICT,
    joined_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (team_id, agent_id)
);

CREATE TABLE factory.runs (
    run_id text PRIMARY KEY,
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    task_ref_id text REFERENCES core.external_task_refs (task_ref_id) ON DELETE SET NULL,
    agent_id text REFERENCES factory.agents (agent_id) ON DELETE SET NULL,
    team_id text REFERENCES factory.teams (team_id) ON DELETE SET NULL,
    workflow_id text,
    status text NOT NULL CHECK (status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED', 'BLOCKED', 'CANCELED', 'UNKNOWN')),
    base_sha text CHECK (base_sha IS NULL OR base_sha ~ '^[0-9a-f]{40}$'),
    head_sha text CHECK (head_sha IS NULL OR head_sha ~ '^[0-9a-f]{40}$'),
    started_at timestamptz,
    ended_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT runs_time_order CHECK (ended_at IS NULL OR started_at IS NULL OR ended_at >= started_at),
    CONSTRAINT runs_completed_has_end CHECK (status NOT IN ('COMPLETED', 'FAILED', 'CANCELED') OR ended_at IS NOT NULL)
);

CREATE UNIQUE INDEX runs_workflow_id_unique ON factory.runs (workflow_id) WHERE workflow_id IS NOT NULL;
CREATE INDEX runs_project_status_idx ON factory.runs (project_id, status);
CREATE INDEX runs_task_ref_idx ON factory.runs (task_ref_id);

CREATE TABLE factory.sessions (
    session_id text PRIMARY KEY,
    run_id text REFERENCES factory.runs (run_id) ON DELETE SET NULL,
    parent_session_id text REFERENCES factory.sessions (session_id) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED,
    agent_id text REFERENCES factory.agents (agent_id) ON DELETE SET NULL,
    model_profile_id text REFERENCES factory.model_profiles (model_profile_id) ON DELETE SET NULL,
    provider text NOT NULL CHECK (provider IN ('OPENCODE', 'CODEX', 'OTHER')),
    source_session_id text NOT NULL,
    role_key text REFERENCES factory.roles (role_key) ON DELETE SET NULL,
    started_at timestamptz,
    ended_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT sessions_source_unique UNIQUE (provider, source_session_id),
    CONSTRAINT sessions_parent_not_self CHECK (parent_session_id IS NULL OR parent_session_id <> session_id),
    CONSTRAINT sessions_time_order CHECK (ended_at IS NULL OR started_at IS NULL OR ended_at >= started_at)
);

CREATE INDEX sessions_run_idx ON factory.sessions (run_id);
CREATE INDEX sessions_parent_idx ON factory.sessions (parent_session_id);

CREATE TABLE factory.acceptance_refs (
    acceptance_ref_id text PRIMARY KEY,
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    task_ref_id text REFERENCES core.external_task_refs (task_ref_id) ON DELETE SET NULL,
    run_id text REFERENCES factory.runs (run_id) ON DELETE SET NULL,
    receipt_id text,
    receipt_kind text NOT NULL CHECK (receipt_kind IN ('QUALITY_RECEIPT', 'INDEPENDENT_REVIEW', 'CI_PIPELINE', 'DEPLOY_SMOKE', 'MANUAL')),
    receipt_ref text NOT NULL,
    verdict text NOT NULL CHECK (verdict IN ('ACCEPT', 'REWORK', 'REJECT', 'BLOCKED', 'INSUFFICIENT_EVIDENCE', 'UNKNOWN')),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT acceptance_refs_receipt_ref_not_blank CHECK (length(btrim(receipt_ref)) > 0)
);

CREATE INDEX acceptance_refs_project_idx ON factory.acceptance_refs (project_id);

CREATE VIEW factory.v_analytics_agents AS
SELECT agent_id, project_id, display_key, agent_kind, status
FROM factory.agents;

CREATE VIEW factory.v_analytics_runs AS
SELECT run_id, project_id, task_ref_id, agent_id, team_id, workflow_id,
       status, base_sha, head_sha, started_at, ended_at, created_at
FROM factory.runs;

CREATE VIEW factory.v_analytics_sessions AS
SELECT session_id, run_id, parent_session_id, agent_id, model_profile_id,
       provider, source_session_id, role_key, started_at, ended_at
FROM factory.sessions;
