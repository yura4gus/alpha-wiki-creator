-- knowledge: documents, revisions, provenance and known-error prevention.

CREATE TABLE knowledge.documents (
    document_id text PRIMARY KEY,
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    path text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('WIKI', 'CANONICAL', 'ADR', 'KNOWN_ERROR', 'CONTRACT', 'OPERATIONS')),
    title text NOT NULL,
    status text NOT NULL CHECK (status IN ('ACTIVE', 'STALE', 'SUPERSEDED', 'RETIRED')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT documents_project_path_unique UNIQUE (project_id, path),
    CONSTRAINT documents_path_not_blank CHECK (length(btrim(path)) > 0)
);

CREATE TABLE knowledge.revisions (
    revision_id text PRIMARY KEY,
    document_id text NOT NULL REFERENCES knowledge.documents (document_id) ON DELETE CASCADE,
    revision_no integer NOT NULL CHECK (revision_no > 0),
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    source_sha text CHECK (source_sha IS NULL OR source_sha ~ '^[0-9a-f]{40}$'),
    author_kind text NOT NULL CHECK (author_kind IN ('AGENT', 'HUMAN', 'TOOL')),
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT revisions_document_no_unique UNIQUE (document_id, revision_no),
    CONSTRAINT revisions_document_sha_unique UNIQUE (document_id, content_sha256)
);

CREATE TABLE knowledge.provenance (
    provenance_id text PRIMARY KEY,
    revision_id text NOT NULL REFERENCES knowledge.revisions (revision_id) ON DELETE CASCADE,
    source_kind text NOT NULL CHECK (source_kind IN ('RAW_DOC', 'GIT', 'RECEIPT', 'TRANSCRIPT', 'EXTERNAL')),
    source_ref text NOT NULL,
    source_sha text CHECK (source_sha IS NULL OR source_sha ~ '^[0-9a-f]{40}$'),
    sha256 text CHECK (sha256 IS NULL OR sha256 ~ '^[0-9a-f]{64}$'),
    extracted_at timestamptz NOT NULL,
    confirmed boolean NOT NULL DEFAULT false,
    CONSTRAINT provenance_unique UNIQUE (revision_id, source_kind, source_ref)
);

CREATE TABLE knowledge.known_errors (
    error_id text PRIMARY KEY,
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    signature text NOT NULL,
    summary text NOT NULL,
    prevention text NOT NULL,
    status text NOT NULL CHECK (status IN ('OPEN', 'MITIGATED', 'RESOLVED')),
    source_sha text CHECK (source_sha IS NULL OR source_sha ~ '^[0-9a-f]{40}$'),
    evidence_ref text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT known_errors_project_signature_unique UNIQUE (project_id, signature)
);

CREATE VIEW knowledge.v_analytics_documents AS
SELECT document_id, project_id, path, kind, status, updated_at
FROM knowledge.documents;

CREATE VIEW knowledge.v_analytics_known_errors AS
SELECT error_id, project_id, status, summary, prevention, source_sha, updated_at
FROM knowledge.known_errors;
