-- governance: canons, contracts, immutable revisions, consumers, checks,
-- exceptions and evidence references.

CREATE TABLE governance.canons (
    canon_id text PRIMARY KEY,
    project_id text REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    scope text NOT NULL CHECK (scope IN ('PLATFORM', 'PROJECT')),
    kind text NOT NULL CHECK (kind IN ('STANDARD', 'ARCHITECTURE', 'PROCESS', 'CONTRACT', 'ROADMAP', 'GATE', 'OPERATIONS')),
    path text NOT NULL UNIQUE,
    title text NOT NULL,
    status text NOT NULL CHECK (status IN ('DRAFT', 'ACTIVE', 'SUPERSEDED', 'RETIRED')),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT canons_scope_project CHECK ((scope = 'PROJECT' AND project_id IS NOT NULL) OR scope = 'PLATFORM'),
    CONSTRAINT canons_path_not_blank CHECK (length(btrim(path)) > 0)
);

CREATE TABLE governance.contracts (
    contract_id text PRIMARY KEY,
    canon_id text REFERENCES governance.canons (canon_id) ON DELETE SET NULL,
    schema_id text NOT NULL,
    version text NOT NULL,
    path text NOT NULL,
    status text NOT NULL CHECK (status IN ('DRAFT', 'ACTIVE', 'SUPERSEDED', 'RETIRED')),
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT contracts_schema_version_unique UNIQUE (schema_id, version)
);

CREATE INDEX contracts_canon_idx ON governance.contracts (canon_id);

CREATE TABLE governance.contract_revisions (
    revision_id text PRIMARY KEY,
    contract_id text NOT NULL REFERENCES governance.contracts (contract_id) ON DELETE CASCADE,
    revision_no integer NOT NULL CHECK (revision_no > 0),
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    source_path text,
    source_sha text CHECK (source_sha IS NULL OR source_sha ~ '^[0-9a-f]{40}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT contract_revisions_unique UNIQUE (contract_id, revision_no),
    CONSTRAINT contract_revisions_sha_unique UNIQUE (contract_id, content_sha256)
);

CREATE TABLE governance.consumers (
    consumer_id text PRIMARY KEY,
    contract_id text NOT NULL REFERENCES governance.contracts (contract_id) ON DELETE CASCADE,
    consumer_name text NOT NULL,
    consumer_kind text NOT NULL CHECK (consumer_kind IN ('MODULE', 'SERVICE', 'REPOSITORY', 'X_PLAN')),
    declared_path text,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT consumers_unique UNIQUE (contract_id, consumer_name)
);

CREATE TABLE governance.checks (
    check_id text PRIMARY KEY,
    canon_id text REFERENCES governance.canons (canon_id) ON DELETE SET NULL,
    contract_id text REFERENCES governance.contracts (contract_id) ON DELETE SET NULL,
    check_key text NOT NULL,
    status text NOT NULL CHECK (status IN ('PASS', 'FAIL', 'PARTIAL', 'BLOCKED', 'NOT_RUN', 'UNKNOWN', 'NOT_APPLICABLE')),
    source_sha text CHECK (source_sha IS NULL OR source_sha ~ '^[0-9a-f]{40}$'),
    evidence_ref text,
    observed_at timestamptz NOT NULL,
    CONSTRAINT checks_target_present CHECK (canon_id IS NOT NULL OR contract_id IS NOT NULL),
    CONSTRAINT checks_identity_unique UNIQUE NULLS NOT DISTINCT (check_key, source_sha)
);

CREATE TABLE governance.exceptions (
    exception_id text PRIMARY KEY,
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    class text NOT NULL CHECK (class IN ('EX-01', 'EX-02', 'EX-03', 'EX-04', 'EX-05', 'EX-06')),
    disposition text NOT NULL CHECK (disposition IN ('NEEDS_OWNER', 'BLOCK', 'DEFERRED', 'RESOLVED')),
    component text NOT NULL,
    failed_gate text,
    owner_action text NOT NULL,
    status text NOT NULL CHECK (status IN ('OPEN', 'RESOLVED')),
    evidence_ref text,
    opened_at timestamptz NOT NULL DEFAULT now(),
    resolved_at timestamptz,
    CONSTRAINT exceptions_resolved_at CHECK ((status = 'RESOLVED' AND resolved_at IS NOT NULL) OR status = 'OPEN')
);

CREATE INDEX exceptions_project_status_idx ON governance.exceptions (project_id, status);

CREATE TABLE governance.evidence_refs (
    evidence_id text PRIMARY KEY,
    project_id text REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    task_ref_id text REFERENCES core.external_task_refs (task_ref_id) ON DELETE SET NULL,
    kind text NOT NULL,
    reference text NOT NULL,
    sha256 text CHECK (sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'),
    source_sha text CHECK (source_sha IS NULL OR source_sha ~ '^[0-9a-f]{40}$'),
    observed_at timestamptz NOT NULL DEFAULT now(),
    freshness_status text NOT NULL DEFAULT 'UNKNOWN' CHECK (freshness_status IN ('CURRENT', 'STALE', 'UNKNOWN')),
    CONSTRAINT evidence_refs_not_blank CHECK (length(btrim(reference)) > 0)
);

CREATE UNIQUE INDEX evidence_refs_dedupe_idx
    ON governance.evidence_refs (kind, reference, coalesce(sha256, ''));

CREATE INDEX evidence_refs_project_idx ON governance.evidence_refs (project_id);

CREATE VIEW governance.v_analytics_canons AS
SELECT canon_id, project_id, scope, kind, path, status
FROM governance.canons;

CREATE VIEW governance.v_analytics_evidence_refs AS
SELECT evidence_id, project_id, task_ref_id, kind, reference, sha256,
       source_sha, observed_at, freshness_status
FROM governance.evidence_refs;
