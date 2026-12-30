-- analytics: read-model projections and metrics. Analytics reads source
-- modules only through module-owned read-only views granted in grants SQL.

CREATE TABLE analytics.projection_state (
    projector_name text PRIMARY KEY,
    watermark_at timestamptz,
    last_event_id text,
    status text NOT NULL CHECK (status IN ('OK', 'PARTIAL', 'STALE', 'UNKNOWN', 'ERROR')),
    source_status jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(source_status) = 'object'),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE analytics.project_metrics (
    project_id text NOT NULL REFERENCES core.projects (project_id) ON DELETE CASCADE,
    metric_id text NOT NULL,
    value_numeric numeric(20, 4),
    value_text text,
    status text NOT NULL CHECK (status IN ('VALUE', 'PARTIAL', 'UNKNOWN', 'NOT_RUN', 'NOT_APPLICABLE')),
    unit text,
    sample_size integer CHECK (sample_size IS NULL OR sample_size >= 0),
    definition text NOT NULL,
    source_sha text CHECK (source_sha IS NULL OR source_sha ~ '^[0-9a-f]{40}$'),
    computed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, metric_id),
    CONSTRAINT project_metrics_unmeasured_null CHECK (
        status NOT IN ('UNKNOWN', 'NOT_RUN', 'NOT_APPLICABLE')
        OR (value_numeric IS NULL AND value_text IS NULL)
    ),
    CONSTRAINT project_metrics_single_value CHECK (NOT (value_numeric IS NOT NULL AND value_text IS NOT NULL)),
    CONSTRAINT project_metrics_metric_not_blank CHECK (length(btrim(metric_id)) > 0)
);

CREATE INDEX project_metrics_status_idx ON analytics.project_metrics (status);

CREATE FUNCTION analytics.refresh_project_metrics(p_project_id text) RETURNS integer
LANGUAGE plpgsql
AS $$
DECLARE
    v_runs integer;
    v_sessions integer;
    v_receipts integer;
    v_accepted integer;
    v_updated integer := 0;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM core.v_analytics_projects WHERE project_id = p_project_id
    ) THEN
        RAISE EXCEPTION 'PROJECT_NOT_FOUND: %', p_project_id
            USING ERRCODE = 'foreign_key_violation';
    END IF;

    SELECT count(*) INTO v_runs
      FROM factory.v_analytics_runs
     WHERE project_id = p_project_id;

    SELECT count(*) INTO v_sessions
      FROM factory.v_analytics_sessions AS s
      JOIN factory.v_analytics_runs AS r ON r.run_id = s.run_id
     WHERE r.project_id = p_project_id;

    SELECT count(*), count(*) FILTER (WHERE overall_verdict = 'ACCEPT')
      INTO v_receipts, v_accepted
      FROM quality.v_analytics_receipts
     WHERE project_id = p_project_id;

    INSERT INTO analytics.project_metrics (
        project_id, metric_id, value_numeric, value_text, status,
        unit, sample_size, definition, computed_at
    )
    VALUES
        (p_project_id, 'agent_runs_total', v_runs, NULL, 'VALUE', 'runs', v_runs,
         'Count of factory.runs rows for the project.', now()),
        (p_project_id, 'sessions_total', v_sessions, NULL, 'VALUE', 'sessions', v_sessions,
         'Count of sessions linked to project runs.', now()),
        (p_project_id, 'quality_receipts_total', v_receipts, NULL, 'VALUE', 'receipts', v_receipts,
         'Count of quality receipts for the project.', now()),
        (p_project_id, 'accepted_receipts_total', v_accepted, NULL, 'VALUE', 'receipts', v_accepted,
         'Count of quality receipts with overall_verdict=ACCEPT for the project.', now())
    ON CONFLICT (project_id, metric_id) DO UPDATE SET
        value_numeric = EXCLUDED.value_numeric,
        value_text = EXCLUDED.value_text,
        status = EXCLUDED.status,
        unit = EXCLUDED.unit,
        sample_size = EXCLUDED.sample_size,
        definition = EXCLUDED.definition,
        computed_at = EXCLUDED.computed_at;
    GET DIAGNOSTICS v_updated = ROW_COUNT;

    INSERT INTO analytics.projection_state (
        projector_name, watermark_at, status, source_status, updated_at
    )
    VALUES (
        'project_metrics:' || p_project_id,
        now(),
        'OK',
        jsonb_build_object('quality_receipts_total', v_receipts),
        now()
    )
    ON CONFLICT (projector_name) DO UPDATE SET
        watermark_at = EXCLUDED.watermark_at,
        status = EXCLUDED.status,
        source_status = EXCLUDED.source_status,
        updated_at = EXCLUDED.updated_at;

    RETURN v_updated;
END;
$$;

CREATE VIEW analytics.v_project_metric_consistency AS
WITH expected AS (
    SELECT
        p.project_id,
        (SELECT count(*) FROM factory.v_analytics_runs AS r WHERE r.project_id = p.project_id) AS runs_total,
        (
            SELECT count(*)
              FROM factory.v_analytics_sessions AS s
              JOIN factory.v_analytics_runs AS r ON r.run_id = s.run_id
             WHERE r.project_id = p.project_id
        ) AS sessions_total,
        (SELECT count(*) FROM quality.v_analytics_receipts AS q WHERE q.project_id = p.project_id) AS receipts_total,
        (
            SELECT count(*)
              FROM quality.v_analytics_receipts AS q
             WHERE q.project_id = p.project_id AND q.overall_verdict = 'ACCEPT'
        ) AS accepted_total
      FROM core.v_analytics_projects AS p
)
SELECT
    e.project_id,
    v.metric_id,
    v.expected_value,
    m.value_numeric AS projected_value,
    CASE
        WHEN m.metric_id IS NULL THEN 'MISSING'
        WHEN m.status <> 'VALUE' THEN 'NON_VALUE'
        WHEN m.value_numeric = v.expected_value THEN 'OK'
        ELSE 'MISMATCH'
    END AS consistency
FROM expected AS e
CROSS JOIN LATERAL (
    VALUES
        ('agent_runs_total', e.runs_total::numeric),
        ('sessions_total', e.sessions_total::numeric),
        ('quality_receipts_total', e.receipts_total::numeric),
        ('accepted_receipts_total', e.accepted_total::numeric)
) AS v(metric_id, expected_value)
LEFT JOIN analytics.project_metrics AS m
    ON m.project_id = e.project_id AND m.metric_id = v.metric_id;
