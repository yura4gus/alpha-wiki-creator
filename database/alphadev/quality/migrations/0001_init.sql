-- quality: quality receipts, Q01-Q15 metrics, critical gates, tests,
-- coverage and acceptance evidence. Critical rejection is enforced by a
-- deferred constraint trigger so ACCEPT cannot commit without all 10 gates
-- and without any FAIL gate.

CREATE TABLE quality.quality_receipts (
    receipt_id text PRIMARY KEY,
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    task_ref_id text REFERENCES core.external_task_refs (task_ref_id) ON DELETE SET NULL,
    run_id text REFERENCES factory.runs (run_id) ON DELETE SET NULL,
    schema_version text NOT NULL DEFAULT 'alpha-wiki.engineering-quality.v1'
        CHECK (schema_version = 'alpha-wiki.engineering-quality.v1'),
    source_sha text NOT NULL CHECK (source_sha ~ '^[0-9a-f]{40}$'),
    candidate_sha text CHECK (candidate_sha IS NULL OR candidate_sha ~ '^[0-9a-f]{40}$'),
    quality_verdict text NOT NULL CHECK (quality_verdict IN ('PASS', 'PARTIAL', 'FAIL', 'INSUFFICIENT_EVIDENCE', 'BLOCKED')),
    resource_verdict text NOT NULL CHECK (resource_verdict IN ('PASS', 'PARTIAL', 'FAIL', 'INSUFFICIENT_EVIDENCE', 'UNKNOWN')),
    overall_verdict text NOT NULL CHECK (overall_verdict IN ('ACCEPT', 'REWORK', 'REJECT', 'BLOCKED', 'INSUFFICIENT_EVIDENCE')),
    receipt_json jsonb NOT NULL CHECK (jsonb_typeof(receipt_json) = 'object'),
    receipt_sha256 text NOT NULL CHECK (receipt_sha256 ~ '^[0-9a-f]{64}$'),
    observed_at timestamptz NOT NULL,
    CONSTRAINT quality_receipts_sha_unique UNIQUE (receipt_sha256)
);

CREATE INDEX quality_receipts_project_idx ON quality.quality_receipts (project_id, observed_at DESC);

CREATE TABLE quality.metric_results (
    receipt_id text NOT NULL REFERENCES quality.quality_receipts (receipt_id) ON DELETE CASCADE,
    metric_id text NOT NULL CHECK (metric_id ~ '^Q(0[1-9]|1[0-5])$'),
    status text NOT NULL CHECK (status IN ('PASS', 'PARTIAL', 'FAIL', 'UNKNOWN', 'NOT_RUN', 'NOT_APPLICABLE')),
    value_text text,
    unit text,
    rationale text,
    PRIMARY KEY (receipt_id, metric_id),
    CONSTRAINT metric_results_unmeasured_null CHECK (status NOT IN ('UNKNOWN', 'NOT_RUN', 'NOT_APPLICABLE') OR value_text IS NULL)
);

CREATE TABLE quality.critical_gate_results (
    receipt_id text NOT NULL REFERENCES quality.quality_receipts (receipt_id) ON DELETE CASCADE,
    gate_name text NOT NULL CHECK (gate_name IN (
        'financial_integrity',
        'security',
        'architecture_integrity',
        'mandatory_acceptance_criteria',
        'exact_sha_evidence_integrity',
        'mandatory_tests',
        'required_independent_review',
        'production_authorization',
        'critical_false_safe',
        'unauthorized_external_effects'
    )),
    status text NOT NULL CHECK (status IN ('PASS', 'FAIL', 'UNKNOWN', 'NOT_RUN', 'NOT_APPLICABLE')),
    rationale text,
    PRIMARY KEY (receipt_id, gate_name)
);

CREATE TABLE quality.test_runs (
    test_run_id text PRIMARY KEY,
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    run_id text REFERENCES factory.runs (run_id) ON DELETE SET NULL,
    source_sha text NOT NULL CHECK (source_sha ~ '^[0-9a-f]{40}$'),
    suite text NOT NULL,
    status text NOT NULL CHECK (status IN ('PASS', 'FAIL', 'PARTIAL', 'BLOCKED', 'NOT_RUN', 'UNKNOWN')),
    passed_tests integer NOT NULL DEFAULT 0 CHECK (passed_tests >= 0),
    failed_tests integer NOT NULL DEFAULT 0 CHECK (failed_tests >= 0),
    skipped_tests integer NOT NULL DEFAULT 0 CHECK (skipped_tests >= 0),
    total_tests integer NOT NULL CHECK (total_tests >= 0),
    duration_ms bigint CHECK (duration_ms IS NULL OR duration_ms >= 0),
    observed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT test_runs_total_matches CHECK (passed_tests + failed_tests + skipped_tests = total_tests),
    CONSTRAINT test_runs_key_unique UNIQUE NULLS NOT DISTINCT (project_id, source_sha, suite, run_id)
);

CREATE TABLE quality.coverage_reports (
    coverage_id text PRIMARY KEY,
    report_key text NOT NULL UNIQUE,
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    run_id text REFERENCES factory.runs (run_id) ON DELETE SET NULL,
    source_sha text NOT NULL CHECK (source_sha ~ '^[0-9a-f]{40}$'),
    scope_path text NOT NULL,
    line_coverage_pct numeric(5, 2) CHECK (line_coverage_pct IS NULL OR (line_coverage_pct >= 0 AND line_coverage_pct <= 100)),
    branch_coverage_pct numeric(5, 2) CHECK (branch_coverage_pct IS NULL OR (branch_coverage_pct >= 0 AND branch_coverage_pct <= 100)),
    observed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT coverage_reports_measured CHECK (line_coverage_pct IS NOT NULL OR branch_coverage_pct IS NOT NULL)
);

CREATE TABLE quality.acceptance_evidence (
    acceptance_id text PRIMARY KEY,
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE RESTRICT,
    task_ref_id text REFERENCES core.external_task_refs (task_ref_id) ON DELETE SET NULL,
    receipt_id text REFERENCES quality.quality_receipts (receipt_id) ON DELETE SET NULL,
    evidence_kind text NOT NULL CHECK (evidence_kind IN ('TEST', 'COVERAGE', 'REVIEW', 'QUALITY_RECEIPT', 'CI_PIPELINE', 'DEPLOY_SMOKE')),
    evidence_ref text NOT NULL,
    source_sha text CHECK (source_sha IS NULL OR source_sha ~ '^[0-9a-f]{40}$'),
    verification_status text NOT NULL CHECK (verification_status IN ('NOT_RUN', 'LOCAL_PASS', 'CI_PASS', 'STAGE_PASS', 'PRODUCTION_PASS', 'UNKNOWN', 'STALE')),
    accepted boolean NOT NULL DEFAULT false,
    observed_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT acceptance_evidence_not_blank CHECK (length(btrim(evidence_ref)) > 0)
);

CREATE UNIQUE INDEX acceptance_evidence_dedupe_idx
    ON quality.acceptance_evidence (evidence_kind, evidence_ref, coalesce(source_sha, ''));

CREATE FUNCTION quality.assert_acceptance_integrity() RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
    target_receipt text;
    verdict text;
    gate_count integer;
    failed_count integer;
BEGIN
    IF TG_OP = 'DELETE' THEN
        target_receipt := OLD.receipt_id;
    ELSE
        target_receipt := NEW.receipt_id;
    END IF;
    SELECT overall_verdict INTO verdict
      FROM quality.quality_receipts
     WHERE receipt_id = target_receipt;
    IF verdict IS NULL OR verdict <> 'ACCEPT' THEN
        RETURN NULL;
    END IF;
    SELECT count(*), count(*) FILTER (WHERE status = 'FAIL')
      INTO gate_count, failed_count
      FROM quality.critical_gate_results
     WHERE receipt_id = target_receipt;
    IF gate_count <> 10 THEN
        RAISE EXCEPTION 'QUALITY_ACCEPT_REQUIRES_10_CRITICAL_GATES: receipt=% gates=%', target_receipt, gate_count
            USING ERRCODE = 'check_violation';
    END IF;
    IF failed_count > 0 THEN
        RAISE EXCEPTION 'QUALITY_ACCEPT_FORBIDS_CRITICAL_GATE_FAILURE: receipt=% failed=%', target_receipt, failed_count
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$;

CREATE CONSTRAINT TRIGGER quality_receipts_acceptance_integrity
    AFTER INSERT OR UPDATE ON quality.quality_receipts
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION quality.assert_acceptance_integrity();

CREATE CONSTRAINT TRIGGER critical_gate_results_acceptance_integrity
    AFTER INSERT OR UPDATE OR DELETE ON quality.critical_gate_results
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION quality.assert_acceptance_integrity();

CREATE VIEW quality.v_analytics_receipts AS
SELECT receipt_id, project_id, task_ref_id, run_id, source_sha, candidate_sha,
       quality_verdict, resource_verdict, overall_verdict, observed_at
FROM quality.quality_receipts;

CREATE VIEW quality.v_analytics_test_runs AS
SELECT test_run_id, project_id, run_id, source_sha, suite, status,
       passed_tests, failed_tests, skipped_tests, total_tests, observed_at
FROM quality.test_runs;
